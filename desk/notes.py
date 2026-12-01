from dataclasses import dataclass


SCHEMA = '''
CREATE TABLE IF NOT EXISTS listening_notes (
    note_id INTEGER PRIMARY KEY,
    rehearsal_id TEXT NOT NULL,
    beat INTEGER NOT NULL,
    text TEXT NOT NULL,
    FOREIGN KEY (rehearsal_id, beat) REFERENCES emitted_frames(rehearsal_id, beat)
)
'''


@dataclass(frozen=True)
class ListeningNote:
    note_id: int
    rehearsal_id: str
    beat: int
    text: str

    def to_wire(self):
        return {
            'note_id': self.note_id, 'rehearsal_id': self.rehearsal_id,
            'beat': self.beat, 'text': self.text,
        }


def save_note(db, rehearsal_id, beat, text):
    row = db.execute(
        'INSERT INTO listening_notes (rehearsal_id, beat, text) VALUES (?, ?, ?)',
        (rehearsal_id, beat, text),
    )
    return ListeningNote(row.lastrowid, rehearsal_id, beat, text)


def list_notes(db, rehearsal_id):
    rows = db.execute(
        'SELECT note_id, beat, text FROM listening_notes WHERE rehearsal_id = ? ORDER BY note_id',
        (rehearsal_id,),
    )
    return [ListeningNote(row['note_id'], rehearsal_id, row['beat'], row['text']) for row in rows]
