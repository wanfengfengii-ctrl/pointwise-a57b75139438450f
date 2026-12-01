import json
from dataclasses import dataclass
from fractions import Fraction

from planning.curve import contribution_at, decode_fraction, encode_fraction
from play.admission import get_admitted_fade, get_playback_opening
from service import BusinessError, encode_json


SCHEMA = '''
CREATE TABLE IF NOT EXISTS fade_holds (
    stop_id TEXT PRIMARY KEY,
    rehearsal_id TEXT NOT NULL,
    fade_id TEXT NOT NULL,
    beat INTEGER NOT NULL,
    contribution TEXT NOT NULL,
    UNIQUE (rehearsal_id, fade_id),
    FOREIGN KEY (rehearsal_id, fade_id) REFERENCES admitted_fades(rehearsal_id, fade_id)
)
'''


@dataclass(frozen=True)
class FadeHold:
    stop_id: str
    rehearsal_id: str
    fade_id: str
    beat: int
    contribution: Fraction

    def provenance(self):
        return {'kind': 'hold', 'stop_id': self.stop_id, 'beat': self.beat}


@dataclass(frozen=True)
class StopReceipt:
    hold: FadeHold

    def to_wire(self):
        return {
            'status': 'confirmed', 'stop_id': self.hold.stop_id,
            'rehearsal_id': self.hold.rehearsal_id, 'fade_id': self.hold.fade_id,
            'beat': self.hold.beat,
            'contribution': encode_fraction(self.hold.contribution),
        }


def _hold_from_row(row):
    return FadeHold(
        row['stop_id'], row['rehearsal_id'], row['fade_id'], row['beat'],
        decode_fraction(json.loads(row['contribution'])),
    )


def get_hold(db, rehearsal_id, fade_id):
    row = db.execute(
        'SELECT * FROM fade_holds WHERE rehearsal_id = ? AND fade_id = ?',
        (rehearsal_id, fade_id),
    ).fetchone()
    return None if row is None else _hold_from_row(row)


def read_stop_receipt(db, stop_id):
    row = db.execute('SELECT * FROM fade_holds WHERE stop_id = ?', (stop_id,)).fetchone()
    return None if row is None else StopReceipt(_hold_from_row(row))


def freeze_fade(db, rehearsal_id, fade_id, stop_id, next_output_beat):
    original = read_stop_receipt(db, stop_id)
    if original is not None:
        if (original.hold.rehearsal_id, original.hold.fade_id) != (rehearsal_id, fade_id):
            raise BusinessError(409, 'STOP_CONFLICT', 'Stop id is bound to a different request')
        return original
    get_playback_opening(db, rehearsal_id)
    issue = get_admitted_fade(db, rehearsal_id, fade_id)
    if issue is None:
        raise BusinessError(409, 'FADE_NOT_ADMITTED', 'Playback has not admitted this fade')
    if get_hold(db, rehearsal_id, fade_id) is not None:
        raise BusinessError(409, 'STOP_ALREADY_REGISTERED', 'Use the original stop id for this fade')
    beat = next_output_beat(db, rehearsal_id)
    value = contribution_at(issue.curve, beat)
    if value is None:
        value = Fraction(0)
    hold = FadeHold(stop_id, rehearsal_id, fade_id, beat, value)
    db.execute(
        '''INSERT INTO fade_holds (stop_id, rehearsal_id, fade_id, beat, contribution)
           VALUES (?, ?, ?, ?, ?)''',
        (stop_id, rehearsal_id, fade_id, beat, encode_json(encode_fraction(value))),
    )
    return StopReceipt(hold)
