def freeze_note_provenance(note):
    return {
        'note_id': note.note_id,
        'text': note.text,
        'anchor': {'rehearsal_id': note.rehearsal_id, 'beat': note.beat},
    }


def freeze_frame_provenance(frame, notes):
    return {
        **frame.to_wire(),
        'notes': [freeze_note_provenance(note) for note in notes],
    }
