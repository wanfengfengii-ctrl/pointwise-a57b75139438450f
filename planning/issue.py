from dataclasses import dataclass

from planning.curve import LinearFade
from planning.preview import load_preview
from service import BusinessError, integer, json_object, text


SCHEMA = '''
CREATE TABLE IF NOT EXISTS issued_fades (
    rehearsal_id TEXT NOT NULL REFERENCES rehearsal_configs(rehearsal_id),
    fade_id TEXT NOT NULL,
    preview_id INTEGER NOT NULL REFERENCES fade_previews(preview_id),
    PRIMARY KEY (rehearsal_id, fade_id)
)
'''


@dataclass(frozen=True)
class IssuedFade:
    rehearsal_id: str
    fade_id: str
    preview_id: int
    curve: LinearFade

    @classmethod
    def from_wire(cls, data):
        data = json_object(data)
        return cls(
            text(data.get('rehearsal_id'), 'rehearsal_id'),
            text(data.get('fade_id'), 'fade_id'),
            integer(data.get('preview_id'), 'preview_id', minimum=1),
            LinearFade.from_wire(data.get('curve')),
        )

    def to_wire(self):
        return {
            'rehearsal_id': self.rehearsal_id,
            'fade_id': self.fade_id,
            'preview_id': self.preview_id,
            'curve': self.curve.to_wire(),
        }


def get_issued_fade(db, rehearsal_id, fade_id):
    row = db.execute(
        'SELECT preview_id FROM issued_fades WHERE rehearsal_id = ? AND fade_id = ?',
        (rehearsal_id, fade_id),
    ).fetchone()
    if row is None:
        return None
    preview = load_preview(db, rehearsal_id, row['preview_id'])
    return IssuedFade(rehearsal_id, fade_id, preview.preview_id, preview.curve)


def issue_fade(db, rehearsal_id, fade_id, preview_id):
    existing = get_issued_fade(db, rehearsal_id, fade_id)
    if existing is not None:
        if existing.preview_id != preview_id:
            raise BusinessError(409, 'ISSUE_CONFLICT', 'Fade id is bound to a different preview')
        return existing
    preview = load_preview(db, rehearsal_id, preview_id)
    db.execute(
        'INSERT INTO issued_fades (rehearsal_id, fade_id, preview_id) VALUES (?, ?, ?)',
        (rehearsal_id, fade_id, preview_id),
    )
    return IssuedFade(rehearsal_id, fade_id, preview_id, preview.curve)
