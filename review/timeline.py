from collections import defaultdict

from desk.notes import list_notes
from play.output import read_frames
from review.provenance import freeze_frame_provenance


def build_timeline(db, rehearsal_id):
    notes_by_beat = defaultdict(list)
    for note in list_notes(db, rehearsal_id):
        notes_by_beat[note.beat].append(note)
    return [
        freeze_frame_provenance(frame, notes_by_beat[frame.beat])
        for frame in read_frames(db, rehearsal_id)
    ]
