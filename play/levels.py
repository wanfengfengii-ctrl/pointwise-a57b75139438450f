from dataclasses import dataclass

from play.admission import get_playback_opening


SCHEMA = '''
CREATE TABLE IF NOT EXISTS manual_levels (
    adjustment_id INTEGER PRIMARY KEY,
    rehearsal_id TEXT NOT NULL REFERENCES playback_openings(rehearsal_id),
    effective_beat INTEGER NOT NULL,
    level INTEGER NOT NULL
)
'''


@dataclass(frozen=True)
class ManualLevel:
    level: int
    effective_beat: int
    adjustment_id: int | None

    def source(self):
        return {'effective_beat': self.effective_beat, 'adjustment_id': self.adjustment_id}

    def to_wire(self):
        return {'level': self.level, **self.source()}


def record_level(db, rehearsal_id, effective_beat, level):
    row = db.execute(
        'INSERT INTO manual_levels (rehearsal_id, effective_beat, level) VALUES (?, ?, ?)',
        (rehearsal_id, effective_beat, level),
    )
    return ManualLevel(level, effective_beat, row.lastrowid)


def get_level_for_beat(db, rehearsal_id, beat):
    row = db.execute(
        '''SELECT level, effective_beat, adjustment_id FROM manual_levels
           WHERE rehearsal_id = ? AND effective_beat <= ?
           ORDER BY effective_beat DESC, adjustment_id DESC LIMIT 1''',
        (rehearsal_id, beat),
    ).fetchone()
    if row is None:
        opening = get_playback_opening(db, rehearsal_id)
        return ManualLevel(opening.config.initial_level, 1, None)
    return ManualLevel(row['level'], row['effective_beat'], row['adjustment_id'])
