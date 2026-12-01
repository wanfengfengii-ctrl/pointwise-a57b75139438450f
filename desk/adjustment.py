from play.levels import record_level
from play.output import next_beat
from service import integer


def adjust(db, rehearsal_id, level):
    value = integer(level, 'level')
    effective_beat = next_beat(db, rehearsal_id)
    return record_level(db, rehearsal_id, effective_beat, value)
