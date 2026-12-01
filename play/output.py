import json
from dataclasses import dataclass

from play.admission import get_playback_opening
from play.holds import realize_due
from play.mix import FrameMix, mix_beat
from service import BusinessError, encode_json


SCHEMA = '''
CREATE TABLE IF NOT EXISTS emitted_frames (
    rehearsal_id TEXT NOT NULL REFERENCES playback_openings(rehearsal_id),
    beat INTEGER NOT NULL,
    document TEXT NOT NULL,
    PRIMARY KEY (rehearsal_id, beat)
)
'''


@dataclass(frozen=True)
class EmittedFrame:
    rehearsal_id: str
    beat: int
    mix: FrameMix

    def to_wire(self):
        return {'rehearsal_id': self.rehearsal_id, 'beat': self.beat, **self.mix.to_wire()}


def _frame_from_row(row):
    return EmittedFrame(row['rehearsal_id'], row['beat'], FrameMix.from_wire(json.loads(row['document'])))


def next_beat(db, rehearsal_id):
    get_playback_opening(db, rehearsal_id)
    row = db.execute(
        'SELECT MAX(beat) AS last_beat FROM emitted_frames WHERE rehearsal_id = ?',
        (rehearsal_id,),
    ).fetchone()
    return 1 if row['last_beat'] is None else row['last_beat'] + 1


def emit_tick(db, rehearsal_id, beat):
    expected = next_beat(db, rehearsal_id)
    if beat != expected:
        raise BusinessError(409, 'WRONG_BEAT', f'Expected beat {expected}')
    realize_due(db, rehearsal_id, beat)
    mix = mix_beat(db, rehearsal_id, beat)
    db.execute(
        'INSERT INTO emitted_frames (rehearsal_id, beat, document) VALUES (?, ?, ?)',
        (rehearsal_id, beat, encode_json(mix.to_wire())),
    )
    return EmittedFrame(rehearsal_id, beat, mix)


def get_frame(db, rehearsal_id, beat):
    row = db.execute(
        'SELECT * FROM emitted_frames WHERE rehearsal_id = ? AND beat = ?',
        (rehearsal_id, beat),
    ).fetchone()
    if row is None:
        raise BusinessError(404, 'FRAME_NOT_FOUND', 'This rehearsal has no output at the requested beat')
    return _frame_from_row(row)


def read_frames(db, rehearsal_id, start=None, end=None):
    sql = 'SELECT * FROM emitted_frames WHERE rehearsal_id = ?'
    params = [rehearsal_id]
    if start is not None:
        sql += ' AND beat >= ?'
        params.append(start)
    if end is not None:
        sql += ' AND beat <= ?'
        params.append(end)
    rows = db.execute(sql + ' ORDER BY beat', params)
    return [_frame_from_row(row) for row in rows]
