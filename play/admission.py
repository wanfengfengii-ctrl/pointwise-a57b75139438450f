import json
from dataclasses import dataclass

from planning.issue import IssuedFade
from service import BusinessError, encode_json
from session.config import RehearsalConfig


OPENING_SCHEMA = '''
CREATE TABLE IF NOT EXISTS playback_openings (
    rehearsal_id TEXT PRIMARY KEY,
    document TEXT NOT NULL
)
'''

ISSUE_SCHEMA = '''
CREATE TABLE IF NOT EXISTS admitted_fades (
    rehearsal_id TEXT NOT NULL REFERENCES playback_openings(rehearsal_id),
    fade_id TEXT NOT NULL,
    document TEXT NOT NULL,
    PRIMARY KEY (rehearsal_id, fade_id)
)
'''


@dataclass(frozen=True)
class PlaybackOpening:
    config: RehearsalConfig

    def to_wire(self):
        return self.config.to_wire()


def get_playback_opening(db, rehearsal_id):
    row = db.execute(
        'SELECT document FROM playback_openings WHERE rehearsal_id = ?', (rehearsal_id,)
    ).fetchone()
    if row is None:
        raise BusinessError(404, 'REHEARSAL_NOT_OPEN', 'Playback has no opening for this rehearsal')
    return PlaybackOpening(RehearsalConfig.from_wire(json.loads(row['document'])))


def accept_opening(db, config):
    db.execute(
        '''INSERT INTO playback_openings (rehearsal_id, document) VALUES (?, ?)
           ON CONFLICT(rehearsal_id) DO NOTHING''',
        (config.rehearsal_id, encode_json(config.to_wire())),
    )
    original = get_playback_opening(db, config.rehearsal_id)
    if original.config != config:
        raise BusinessError(409, 'OPENING_CONFLICT', 'Playback opening parameters differ')
    return original


def _load_issue(row):
    return IssuedFade.from_wire(json.loads(row['document']))


def get_admitted_fade(db, rehearsal_id, fade_id):
    row = db.execute(
        'SELECT document FROM admitted_fades WHERE rehearsal_id = ? AND fade_id = ?',
        (rehearsal_id, fade_id),
    ).fetchone()
    return None if row is None else _load_issue(row)


def accept_issue(db, issue):
    get_playback_opening(db, issue.rehearsal_id)
    db.execute(
        '''INSERT INTO admitted_fades (rehearsal_id, fade_id, document) VALUES (?, ?, ?)
           ON CONFLICT(rehearsal_id, fade_id) DO NOTHING''',
        (issue.rehearsal_id, issue.fade_id, encode_json(issue.to_wire())),
    )
    original = get_admitted_fade(db, issue.rehearsal_id, issue.fade_id)
    if original != issue:
        raise BusinessError(409, 'ISSUE_CONFLICT', 'Playback already admitted different material')
    return original


def list_admitted_fades(db, rehearsal_id):
    rows = db.execute(
        'SELECT document FROM admitted_fades WHERE rehearsal_id = ? ORDER BY fade_id',
        (rehearsal_id,),
    )
    return [_load_issue(row) for row in rows]
