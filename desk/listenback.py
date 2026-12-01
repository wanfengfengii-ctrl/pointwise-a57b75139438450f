from play.admission import get_playback_opening
from play.output import read_frames
from service import BusinessError


def excerpt_frames(db, rehearsal_id, start_beat, end_beat):
    get_playback_opening(db, rehearsal_id)
    if start_beat > end_beat:
        raise BusinessError(400, 'REVERSED_SPAN', 'Excerpt start is after its end')
    frames = read_frames(db, rehearsal_id, start_beat, end_beat)
    if len(frames) != end_beat - start_beat + 1:
        raise BusinessError(409, 'INCOMPLETE_EXCERPT', 'Some requested beats have no output')
    return frames
