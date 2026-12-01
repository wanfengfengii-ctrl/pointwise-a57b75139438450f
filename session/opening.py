import json
from dataclasses import dataclass

from service import BusinessError
from session.config import RehearsalConfig, save_draft_config


@dataclass(frozen=True)
class OpeningRecord:
    config: RehearsalConfig

    def to_wire(self):
        return self.config.to_wire()


def get_opening(db, rehearsal_id):
    row = db.execute(
        'SELECT document FROM rehearsal_configs WHERE rehearsal_id = ? AND opened = 1',
        (rehearsal_id,),
    ).fetchone()
    if row is None:
        return None
    return OpeningRecord(RehearsalConfig.from_wire(json.loads(row['document'])))


def open_rehearsal(db, config):
    original = get_opening(db, config.rehearsal_id)
    if original is not None:
        if original.config != config:
            raise BusinessError(409, 'OPENING_CONFLICT', 'Opening parameters differ')
        return original
    save_draft_config(db, config)
    db.execute(
        'UPDATE rehearsal_configs SET opened = 1 WHERE rehearsal_id = ?',
        (config.rehearsal_id,),
    )
    return OpeningRecord(config)
