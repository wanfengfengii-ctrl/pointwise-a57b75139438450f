import json
from dataclasses import dataclass

from planning.curve import decode_fraction, encode_fraction
from service import BusinessError, encode_json, integer, text


SCHEMA = '''
CREATE TABLE IF NOT EXISTS control_stops (
    stop_id TEXT PRIMARY KEY,
    rehearsal_id TEXT NOT NULL,
    fade_id TEXT NOT NULL,
    receipt TEXT,
    UNIQUE (rehearsal_id, fade_id),
    FOREIGN KEY (rehearsal_id, fade_id) REFERENCES issued_fades(rehearsal_id, fade_id)
)
'''


@dataclass(frozen=True)
class ControlStopRecord:
    stop_id: str
    rehearsal_id: str
    fade_id: str
    receipt: dict | None

    def to_wire(self):
        if self.receipt is not None:
            return self.receipt
        return {
            'status': 'pending', 'stop_id': self.stop_id,
            'rehearsal_id': self.rehearsal_id, 'fade_id': self.fade_id,
        }

    def scheduled(self):
        return self.receipt is not None and self.receipt.get('status') == 'scheduled'

    def confirmed(self):
        return self.receipt is not None and self.receipt.get('status') == 'confirmed'


def get_stop_record(db, stop_id):
    row = db.execute('SELECT * FROM control_stops WHERE stop_id = ?', (stop_id,)).fetchone()
    if row is None:
        return None
    receipt = json.loads(row['receipt']) if row['receipt'] is not None else None
    return ControlStopRecord(row['stop_id'], row['rehearsal_id'], row['fade_id'], receipt)


def register_stop(db, rehearsal_id, fade_id, stop_id):
    previous = get_stop_record(db, stop_id)
    if previous is not None:
        if (previous.rehearsal_id, previous.fade_id) != (rehearsal_id, fade_id):
            raise BusinessError(409, 'STOP_CONFLICT', 'Stop id is bound to a different request')
        return previous
    target = db.execute(
        'SELECT stop_id FROM control_stops WHERE rehearsal_id = ? AND fade_id = ?',
        (rehearsal_id, fade_id),
    ).fetchone()
    if target is not None:
        raise BusinessError(409, 'STOP_ALREADY_REGISTERED', 'Use the original stop id for this fade')
    db.execute(
        'INSERT INTO control_stops (stop_id, rehearsal_id, fade_id) VALUES (?, ?, ?)',
        (stop_id, rehearsal_id, fade_id),
    )
    return get_stop_record(db, stop_id)


def record_receipt(db, original, reply):
    current = get_stop_record(db, original.stop_id)
    if current.receipt is not None and current.receipt.get('status') == 'confirmed':
        return current
    if not isinstance(reply, dict) or reply.get('status') not in ('confirmed', 'scheduled'):
        return current
    identity = (reply.get('stop_id'), reply.get('rehearsal_id'), reply.get('fade_id'))
    if identity != (current.stop_id, current.rehearsal_id, current.fade_id):
        return current
    try:
        pause_id = reply.get('pause_id')
        if pause_id is not None:
            pause_id = text(pause_id, 'pause_id')
        if reply.get('status') == 'scheduled':
            effective_beat = integer(reply.get('effective_beat'), 'effective_beat', minimum=1)
            scheduled = {
                'status': 'scheduled', 'stop_id': current.stop_id,
                'rehearsal_id': current.rehearsal_id, 'fade_id': current.fade_id,
                'pause_id': pause_id, 'effective_beat': effective_beat,
            }
            db.execute(
                'UPDATE control_stops SET receipt = ? WHERE stop_id = ?',
                (encode_json(scheduled), current.stop_id),
            )
            return get_stop_record(db, current.stop_id)
        beat = integer(reply.get('beat'), 'beat', minimum=1)
        contribution = encode_fraction(decode_fraction(reply.get('contribution')))
    except BusinessError:
        return current
    receipt = {
        'status': 'confirmed', 'stop_id': current.stop_id,
        'rehearsal_id': current.rehearsal_id, 'fade_id': current.fade_id,
        'beat': beat, 'contribution': contribution,
    }
    if pause_id is not None:
        receipt['pause_id'] = pause_id
    db.execute(
        'UPDATE control_stops SET receipt = ? WHERE stop_id = ?',
        (encode_json(receipt), current.stop_id),
    )
    return get_stop_record(db, current.stop_id)
