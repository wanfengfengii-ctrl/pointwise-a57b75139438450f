from desk.notes import save_note
from play.output import get_frame
from service import integer, text


def mark_frame(db, rehearsal_id, beat, comment):
    beat = integer(beat, 'beat', minimum=1)
    comment = text(comment, 'text')
    original = get_frame(db, rehearsal_id, beat)
    note = save_note(db, original.rehearsal_id, original.beat, comment)
    return note, original
