import json
from dataclasses import dataclass

from planning.curve import decode_fraction, encode_fraction
from planning.delivery import PlaybackUnavailable
from planning.issue import get_issued_fade
from service import BusinessError, encode_json, integer, text, transaction


SCHEMA = '''
CREATE TABLE IF NOT EXISTS control_pairs (
    pause_id TEXT PRIMARY KEY,
    rehearsal_id TEXT NOT NULL,
    fade_ids TEXT NOT NULL,
    receipt TEXT,
    FOREIGN KEY (rehearsal_id) REFERENCES rehearsal_configs(rehearsal_id)
)
'''


@dataclass(frozen=True)
class ControlPairRecord:
    pause_id: str
    rehearsal_id: str
    fade_ids: tuple[str, ...]
    receipt: dict | None

    def to_wire(self):
        if self.receipt is not None:
            return self.receipt
        return {
            'status': 'pending', 'rehearsal_id': self.rehearsal_id,
            'pause_id': self.pause_id, 'fade_ids': list(self.fade_ids),
        }

    def settled(self):
        return self.receipt is not None and self.receipt.get('status') == 'confirmed'


def get_pair_record(db, pause_id):
    row = db.execute('SELECT * FROM control_pairs WHERE pause_id = ?', (pause_id,)).fetchone()
    if row is None:
        return None
    receipt = json.loads(row['receipt']) if row['receipt'] is not None else None
    return ControlPairRecord(row['pause_id'], row['rehearsal_id'], tuple(json.loads(row['fade_ids'])), receipt)


def _has_confirmed_stop(db, rehearsal_id, fade_id):
    row = db.execute(
        'SELECT receipt FROM control_stops WHERE rehearsal_id = ? AND fade_id = ?',
        (rehearsal_id, fade_id),
    ).fetchone()
    if row is None or row['receipt'] is None:
        return False
    return json.loads(row['receipt']).get('status') == 'confirmed'


def _has_confirmed_pair(db, rehearsal_id):
    rows = db.execute(
        'SELECT receipt FROM control_pairs WHERE rehearsal_id = ?', (rehearsal_id,),
    ).fetchall()
    return any(row['receipt'] is not None and json.loads(row['receipt']).get('status') == 'confirmed' for row in rows)


def register_pair(db, rehearsal_id, pause_id, fade_ids):
    previous = get_pair_record(db, pause_id)
    if previous is not None:
        if (previous.rehearsal_id, previous.fade_ids) != (rehearsal_id, tuple(fade_ids)):
            raise BusinessError(409, 'PAIR_CONFLICT', 'Pause id is bound to a different request')
        return previous
    for fade_id in fade_ids:
        if get_issued_fade(db, rehearsal_id, fade_id) is None:
            raise BusinessError(404, 'FADE_NOT_FOUND', 'No issued fade in this rehearsal')
        if _has_confirmed_stop(db, rehearsal_id, fade_id):
            raise BusinessError(409, 'STOP_ALREADY_REGISTERED', 'A single stop already covers this fade')
    if _has_confirmed_pair(db, rehearsal_id):
        raise BusinessError(409, 'PAIR_ALREADY_REGISTERED', 'This rehearsal already has a pair pause')
    db.execute(
        'INSERT INTO control_pairs (pause_id, rehearsal_id, fade_ids) VALUES (?, ?, ?)',
        (pause_id, rehearsal_id, encode_json(list(fade_ids))),
    )
    return get_pair_record(db, pause_id)


def record_receipt(db, original, reply):
    current = get_pair_record(db, original.pause_id)
    if not isinstance(reply, dict) or reply.get('status') != 'confirmed':
        return current
    if (reply.get('pause_id'), reply.get('rehearsal_id')) != (current.pause_id, current.rehearsal_id):
        return current
    fade_ids = reply.get('fade_ids')
    if not isinstance(fade_ids, list) or tuple(fade_ids) != current.fade_ids:
        return current
    if reply.get('stop_policy') not in ('heard', 'resume'):
        return current
    try:
        start = integer(reply.get('start_beat'), 'start_beat', minimum=1)
        resume = integer(reply.get('resume_beat'), 'resume_beat', minimum=1)
        contributions = _contributions(reply.get('contributions'))
    except BusinessError:
        return current
    receipt = {
        'status': 'confirmed', 'rehearsal_id': current.rehearsal_id,
        'pause_id': current.pause_id, 'fade_ids': list(current.fade_ids),
        'stop_policy': reply['stop_policy'], 'start_beat': start, 'resume_beat': resume,
        'contributions': contributions,
    }
    db.execute(
        'UPDATE control_pairs SET receipt = ? WHERE pause_id = ?',
        (encode_json(receipt), current.pause_id),
    )
    return get_pair_record(db, current.pause_id)


def _contributions(raw):
    if not isinstance(raw, list):
        raise BusinessError(400, 'INVALID_INPUT', 'contributions must be a list')
    items = []
    for item in raw:
        if not isinstance(item, dict):
            raise BusinessError(400, 'INVALID_INPUT', 'contribution must be an object')
        items.append({
            'fade_id': text(item.get('fade_id'), 'fade_id'),
            'preview_id': integer(item.get('preview_id'), 'preview_id', minimum=1),
            'value': encode_fraction(decode_fraction(item.get('value'))),
        })
    return items


def _settle(path, original, fetch):
    if original.settled():
        return original
    try:
        reply = fetch()
    except PlaybackUnavailable:
        reply = None
    except BusinessError as exc:
        if exc.code in ('FADE_NOT_ADMITTED', 'FADE_NOT_FOUND', 'REHEARSAL_NOT_OPEN'):
            reply = None
        else:
            if original.receipt is None:
                with transaction(path, write=True) as db:
                    db.execute(
                        'DELETE FROM control_pairs WHERE pause_id = ? AND receipt IS NULL',
                        (original.pause_id,),
                    )
            raise
    if reply is None:
        with transaction(path) as db:
            return get_pair_record(db, original.pause_id)
    with transaction(path, write=True) as db:
        return record_receipt(db, original, reply)


def submit_pair(path, playback, rehearsal_id, pause_id, fade_ids):
    with transaction(path, write=True) as db:
        original = register_pair(db, rehearsal_id, pause_id, fade_ids)
    return _settle(
        path, original,
        lambda: playback.send_pair(rehearsal_id, pause_id, fade_ids),
    )


def query_pair(path, playback, pause_id):
    with transaction(path) as db:
        original = get_pair_record(db, pause_id)
    if original is None:
        raise BusinessError(404, 'PAUSE_NOT_FOUND', 'No pair pause with this id')
    return _settle(path, original, lambda: playback.find_pair(pause_id))
