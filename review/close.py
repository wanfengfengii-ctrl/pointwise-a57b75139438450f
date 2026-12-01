import json
from dataclasses import dataclass

from play.admission import get_playback_opening
from review.timeline import build_timeline
from service import BusinessError, encode_json


SCHEMA = '''
CREATE TABLE IF NOT EXISTS closeouts (
    close_id TEXT PRIMARY KEY,
    rehearsal_id TEXT NOT NULL REFERENCES playback_openings(rehearsal_id),
    document TEXT NOT NULL
)
'''


@dataclass(frozen=True)
class CloseoutRecord:
    close_id: str
    rehearsal_id: str
    opening: dict
    timeline: list

    def to_wire(self):
        return {
            'close_id': self.close_id, 'rehearsal_id': self.rehearsal_id,
            'opening': self.opening, 'timeline': self.timeline,
        }


def load_closeout(db, close_id):
    row = db.execute('SELECT * FROM closeouts WHERE close_id = ?', (close_id,)).fetchone()
    if row is None:
        return None
    original = json.loads(row['document'])
    return CloseoutRecord(close_id, row['rehearsal_id'], original['opening'], original['timeline'])


def close_rehearsal(db, rehearsal_id, close_id):
    existing = load_closeout(db, close_id)
    if existing is not None:
        if existing.rehearsal_id != rehearsal_id:
            raise BusinessError(409, 'CLOSE_CONFLICT', 'Close id is bound to a different rehearsal')
        return existing
    opening = get_playback_opening(db, rehearsal_id)
    record = CloseoutRecord(close_id, rehearsal_id, opening.to_wire(), build_timeline(db, rehearsal_id))
    db.execute(
        'INSERT INTO closeouts (close_id, rehearsal_id, document) VALUES (?, ?, ?)',
        (close_id, rehearsal_id, encode_json(record.to_wire())),
    )
    return record
