import json
from dataclasses import dataclass

from service import BusinessError, encode_json, integer, json_object, text
from session.segments import ProgramSegment, validate_segments


SCHEMA = '''
CREATE TABLE IF NOT EXISTS rehearsal_configs (
    rehearsal_id TEXT PRIMARY KEY,
    document TEXT NOT NULL,
    opened INTEGER NOT NULL DEFAULT 0 CHECK (opened IN (0, 1))
)
'''


@dataclass(frozen=True)
class RehearsalConfig:
    rehearsal_id: str
    segments: tuple[ProgramSegment, ...]
    initial_level: int

    def __post_init__(self):
        text(self.rehearsal_id, 'rehearsal_id')
        integer(self.initial_level, 'initial_level')
        object.__setattr__(self, 'segments', validate_segments(self.segments))

    @classmethod
    def from_wire(cls, data):
        data = json_object(data)
        return cls(data.get('rehearsal_id'), data.get('segments'), data.get('initial_level'))

    def to_wire(self):
        return {
            'rehearsal_id': self.rehearsal_id,
            'segments': [segment.to_wire() for segment in self.segments],
            'initial_level': self.initial_level,
        }


def load_config(db, rehearsal_id):
    row = db.execute(
        'SELECT document FROM rehearsal_configs WHERE rehearsal_id = ?', (rehearsal_id,)
    ).fetchone()
    if row is None:
        return None
    return RehearsalConfig.from_wire(json.loads(row['document']))


def save_draft_config(db, config):
    row = db.execute(
        '''INSERT INTO rehearsal_configs (rehearsal_id, document) VALUES (?, ?)
           ON CONFLICT(rehearsal_id) DO UPDATE SET document = excluded.document
           WHERE rehearsal_configs.opened = 0''',
        (config.rehearsal_id, encode_json(config.to_wire())),
    )
    if row.rowcount == 0:
        raise BusinessError(409, 'OPENING_CONFLICT', 'Opening configuration is already fixed')
    return config


def insert_config_if_absent(db, config):
    db.execute(
        '''INSERT INTO rehearsal_configs (rehearsal_id, document) VALUES (?, ?)
           ON CONFLICT(rehearsal_id) DO NOTHING''',
        (config.rehearsal_id, encode_json(config.to_wire())),
    )
    return load_config(db, config.rehearsal_id)
