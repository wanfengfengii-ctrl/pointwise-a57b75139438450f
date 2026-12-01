import json
from dataclasses import dataclass
from fractions import Fraction

from planning.curve import contribution_at, decode_fraction, encode_fraction
from play.admission import get_admitted_fade, get_playback_opening
from play.pair import get_rehearsal_pair
from service import BusinessError, encode_json


SCHEMA = '''
CREATE TABLE IF NOT EXISTS fade_holds (
    stop_id TEXT PRIMARY KEY,
    rehearsal_id TEXT NOT NULL,
    fade_id TEXT NOT NULL,
    beat INTEGER NOT NULL,
    contribution TEXT NOT NULL,
    pause_id TEXT,
    UNIQUE (rehearsal_id, fade_id),
    FOREIGN KEY (rehearsal_id, fade_id) REFERENCES admitted_fades(rehearsal_id, fade_id)
)
'''

SCHEDULED_SCHEMA = '''
CREATE TABLE IF NOT EXISTS scheduled_stops (
    stop_id TEXT PRIMARY KEY,
    rehearsal_id TEXT NOT NULL,
    fade_id TEXT NOT NULL,
    pause_id TEXT NOT NULL,
    effective_beat INTEGER NOT NULL,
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
    pause_id: str | None = None

    def provenance(self):
        return {'kind': 'hold', 'stop_id': self.stop_id, 'beat': self.beat}


@dataclass(frozen=True)
class StopReceipt:
    hold: FadeHold

    def to_wire(self):
        document = {
            'status': 'confirmed', 'stop_id': self.hold.stop_id,
            'rehearsal_id': self.hold.rehearsal_id, 'fade_id': self.hold.fade_id,
            'beat': self.hold.beat,
            'contribution': encode_fraction(self.hold.contribution),
        }
        if self.hold.pause_id is not None:
            document['pause_id'] = self.hold.pause_id
        return document


@dataclass(frozen=True)
class ScheduledStop:
    stop_id: str
    rehearsal_id: str
    fade_id: str
    pause_id: str
    effective_beat: int

    def to_wire(self):
        return {
            'status': 'scheduled', 'stop_id': self.stop_id,
            'rehearsal_id': self.rehearsal_id, 'fade_id': self.fade_id,
            'pause_id': self.pause_id, 'effective_beat': self.effective_beat,
        }


def _hold_from_row(row):
    return FadeHold(
        row['stop_id'], row['rehearsal_id'], row['fade_id'], row['beat'],
        decode_fraction(json.loads(row['contribution'])), row['pause_id'],
    )


def get_hold(db, rehearsal_id, fade_id):
    row = db.execute(
        'SELECT * FROM fade_holds WHERE rehearsal_id = ? AND fade_id = ?',
        (rehearsal_id, fade_id),
    ).fetchone()
    return None if row is None else _hold_from_row(row)


def get_scheduled(db, rehearsal_id, fade_id):
    row = db.execute(
        'SELECT * FROM scheduled_stops WHERE rehearsal_id = ? AND fade_id = ?',
        (rehearsal_id, fade_id),
    ).fetchone()
    if row is None:
        return None
    return ScheduledStop(
        row['stop_id'], row['rehearsal_id'], row['fade_id'], row['pause_id'], row['effective_beat'],
    )


def read_stop_receipt(db, stop_id):
    row = db.execute('SELECT * FROM fade_holds WHERE stop_id = ?', (stop_id,)).fetchone()
    if row is not None:
        return StopReceipt(_hold_from_row(row))
    row = db.execute('SELECT * FROM scheduled_stops WHERE stop_id = ?', (stop_id,)).fetchone()
    if row is not None:
        return ScheduledStop(
            row['stop_id'], row['rehearsal_id'], row['fade_id'], row['pause_id'], row['effective_beat'],
        )
    return None


def has_stop(db, rehearsal_id, fade_id):
    return get_hold(db, rehearsal_id, fade_id) is not None or get_scheduled(db, rehearsal_id, fade_id) is not None


def _insert_hold(db, hold):
    db.execute(
        '''INSERT INTO fade_holds (stop_id, rehearsal_id, fade_id, beat, contribution, pause_id)
           VALUES (?, ?, ?, ?, ?, ?)''',
        (
            hold.stop_id, hold.rehearsal_id, hold.fade_id, hold.beat,
            encode_json(encode_fraction(hold.contribution)), hold.pause_id,
        ),
    )
    return StopReceipt(hold)


def freeze_fade(db, rehearsal_id, fade_id, stop_id, next_output_beat):
    original = read_stop_receipt(db, stop_id)
    if original is not None:
        identity = (
            original.rehearsal_id, original.fade_id,
        )
        if identity != (rehearsal_id, fade_id):
            raise BusinessError(409, 'STOP_CONFLICT', 'Stop id is bound to a different request')
        return original
    get_playback_opening(db, rehearsal_id)
    issue = get_admitted_fade(db, rehearsal_id, fade_id)
    if issue is None:
        raise BusinessError(409, 'FADE_NOT_ADMITTED', 'Playback has not admitted this fade')
    if has_stop(db, rehearsal_id, fade_id):
        raise BusinessError(409, 'STOP_ALREADY_REGISTERED', 'Use the original stop id for this fade')
    beat = next_output_beat(db, rehearsal_id)
    pair = get_rehearsal_pair(db, rehearsal_id)
    if pair is not None and fade_id in pair.fade_ids and not pair.window_finished(beat):
        if pair.stop_policy == 'heard':
            value = pair.value_for(fade_id)
            hold = FadeHold(stop_id, rehearsal_id, fade_id, beat, value, pair.pause_id)
            return _insert_hold(db, hold)
        db.execute(
            '''INSERT INTO scheduled_stops (stop_id, rehearsal_id, fade_id, pause_id, effective_beat)
               VALUES (?, ?, ?, ?, ?)''',
            (stop_id, rehearsal_id, fade_id, pair.pause_id, pair.resume_beat),
        )
        return ScheduledStop(stop_id, rehearsal_id, fade_id, pair.pause_id, pair.resume_beat)
    value = contribution_at(issue.curve, beat)
    if value is None:
        value = Fraction(0)
    hold = FadeHold(stop_id, rehearsal_id, fade_id, beat, value)
    return _insert_hold(db, hold)


def realize_due(db, rehearsal_id, beat):
    rows = db.execute(
        'SELECT * FROM scheduled_stops WHERE rehearsal_id = ? AND effective_beat = ?',
        (rehearsal_id, beat),
    ).fetchall()
    for row in rows:
        issue = get_admitted_fade(db, rehearsal_id, row['fade_id'])
        if issue is None:
            raise BusinessError(409, 'FADE_NOT_ADMITTED', 'Playback has not admitted this fade')
        value = contribution_at(issue.curve, beat)
        if value is None:
            value = Fraction(0)
        hold = FadeHold(
            row['stop_id'], rehearsal_id, row['fade_id'], beat, value, row['pause_id'],
        )
        _insert_hold(db, hold)
        db.execute('DELETE FROM scheduled_stops WHERE stop_id = ?', (row['stop_id'],))
