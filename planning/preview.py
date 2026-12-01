from dataclasses import dataclass

from planning.curve import LinearFade, contribution_at, encode_fraction
from service import BusinessError
from session.opening import get_opening


SCHEMA = '''
CREATE TABLE IF NOT EXISTS fade_previews (
    preview_id INTEGER PRIMARY KEY,
    rehearsal_id TEXT NOT NULL REFERENCES rehearsal_configs(rehearsal_id),
    start_beat INTEGER NOT NULL,
    end_beat INTEGER NOT NULL,
    start_level INTEGER NOT NULL,
    end_level INTEGER NOT NULL,
    UNIQUE (rehearsal_id, start_beat, end_beat, start_level, end_level)
)
'''


@dataclass(frozen=True)
class FadePreview:
    preview_id: int
    rehearsal_id: str
    curve: LinearFade

    def to_wire(self):
        values = [
            {'beat': beat, 'value': encode_fraction(contribution_at(self.curve, beat))}
            for beat in range(self.curve.start_beat, self.curve.end_beat + 1)
        ]
        return {
            'preview_id': self.preview_id,
            'rehearsal_id': self.rehearsal_id,
            'curve': self.curve.to_wire(),
            'values': values,
        }


def _from_row(row):
    curve = LinearFade.from_wire(dict(row))
    return FadePreview(row['preview_id'], row['rehearsal_id'], curve)


def create_preview(db, rehearsal_id, curve):
    if get_opening(db, rehearsal_id) is None:
        raise BusinessError(404, 'REHEARSAL_NOT_OPEN', 'Open the rehearsal before previewing')
    params = (rehearsal_id, curve.start_beat, curve.end_beat, curve.start_level, curve.end_level)
    db.execute(
        '''INSERT INTO fade_previews (rehearsal_id, start_beat, end_beat, start_level, end_level)
           VALUES (?, ?, ?, ?, ?)
           ON CONFLICT(rehearsal_id, start_beat, end_beat, start_level, end_level) DO NOTHING''',
        params,
    )
    row = db.execute(
        '''SELECT * FROM fade_previews WHERE rehearsal_id = ? AND start_beat = ? AND end_beat = ?
           AND start_level = ? AND end_level = ?''',
        params,
    ).fetchone()
    return _from_row(row)


def load_preview(db, rehearsal_id, preview_id):
    row = db.execute(
        'SELECT * FROM fade_previews WHERE rehearsal_id = ? AND preview_id = ?',
        (rehearsal_id, preview_id),
    ).fetchone()
    if row is None:
        raise BusinessError(404, 'PREVIEW_NOT_FOUND', 'No matching preview in this rehearsal')
    return _from_row(row)
