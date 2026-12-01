from session.config import RehearsalConfig, insert_config_if_absent
from session.segments import ProgramSegment


def seed_rehearsal(db, rehearsal_id):
    default = RehearsalConfig(
        rehearsal_id,
        (
            ProgramSegment('intro', '片头'),
            ProgramSegment('bridge', '桥边对白'),
            ProgramSegment('outro', '尾声'),
        ),
        0,
    )
    return insert_config_if_absent(db, default)
