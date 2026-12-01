import json
from dataclasses import dataclass
from fractions import Fraction

from planning.curve import contribution_at, decode_fraction, encode_fraction
from play.admission import get_admitted_fade, get_playback_opening
from service import BusinessError, encode_json


# One policy is published for the whole service. Both branches are implemented; this
# constant picks the branch the playback desk actually announces.
STOP_POLICY = 'resume'

SCHEMA = '''
CREATE TABLE IF NOT EXISTS pair_pauses (
    pause_id TEXT PRIMARY KEY,
    rehearsal_id TEXT NOT NULL,
    document TEXT NOT NULL,
    UNIQUE (rehearsal_id),
    FOREIGN KEY (rehearsal_id) REFERENCES playback_openings(rehearsal_id)
)
'''


@dataclass(frozen=True)
class PairContribution:
    fade_id: str
    preview_id: int
    value: Fraction

    def to_wire(self):
        return {
            'fade_id': self.fade_id, 'preview_id': self.preview_id,
            'value': encode_fraction(self.value),
        }


@dataclass(frozen=True)
class PairPause:
    pause_id: str
    rehearsal_id: str
    fade_ids: tuple[str, ...]
    start_beat: int
    resume_beat: int
    contributions: tuple[PairContribution, ...]
    stop_policy: str

    def value_for(self, fade_id):
        for item in self.contributions:
            if item.fade_id == fade_id:
                return item.value
        raise KeyError(fade_id)

    def covers_window_beat(self, beat):
        return self.start_beat <= beat <= self.start_beat + 1

    def window_finished(self, next_open_beat):
        return next_open_beat > self.start_beat + 1

    def to_wire(self):
        return {
            'status': 'confirmed',
            'rehearsal_id': self.rehearsal_id,
            'pause_id': self.pause_id,
            'fade_ids': list(self.fade_ids),
            'stop_policy': self.stop_policy,
            'start_beat': self.start_beat,
            'resume_beat': self.resume_beat,
            'contributions': [item.to_wire() for item in self.contributions],
        }

    def to_document(self):
        return {
            'pause_id': self.pause_id,
            'rehearsal_id': self.rehearsal_id,
            'fade_ids': list(self.fade_ids),
            'start_beat': self.start_beat,
            'resume_beat': self.resume_beat,
            'stop_policy': self.stop_policy,
            'contributions': [item.to_wire() for item in self.contributions],
        }

    @classmethod
    def from_document(cls, document):
        contributions = tuple(
            PairContribution(item['fade_id'], item['preview_id'], decode_fraction(item['value']))
            for item in document['contributions']
        )
        return cls(
            document['pause_id'], document['rehearsal_id'], tuple(document['fade_ids']),
            document['start_beat'], document['resume_beat'], contributions,
            document['stop_policy'],
        )


def get_pair_pause(db, pause_id):
    row = db.execute(
        'SELECT document FROM pair_pauses WHERE pause_id = ?', (pause_id,),
    ).fetchone()
    if row is None:
        return None
    return PairPause.from_document(json.loads(row['document']))


def get_rehearsal_pair(db, rehearsal_id):
    row = db.execute(
        'SELECT document FROM pair_pauses WHERE rehearsal_id = ?', (rehearsal_id,),
    ).fetchone()
    if row is None:
        return None
    return PairPause.from_document(json.loads(row['document']))


def first_open_beat(db, rehearsal_id):
    get_playback_opening(db, rehearsal_id)
    row = db.execute(
        'SELECT MAX(beat) AS last_beat FROM emitted_frames WHERE rehearsal_id = ?',
        (rehearsal_id,),
    ).fetchone()
    return 1 if row['last_beat'] is None else row['last_beat'] + 1


def _has_stop(db, rehearsal_id, fade_id):
    for table in ('fade_holds', 'scheduled_stops'):
        row = db.execute(
            f'SELECT 1 FROM {table} WHERE rehearsal_id = ? AND fade_id = ?',
            (rehearsal_id, fade_id),
        ).fetchone()
        if row is not None:
            return True
    return False


def accept_pair_pause(db, rehearsal_id, pause_id, fade_ids):
    existing = get_pair_pause(db, pause_id)
    if existing is not None:
        if (existing.rehearsal_id, tuple(existing.fade_ids)) != (rehearsal_id, tuple(fade_ids)):
            raise BusinessError(409, 'PAIR_CONFLICT', 'Pause id is bound to a different request')
        return existing
    if get_rehearsal_pair(db, rehearsal_id) is not None:
        raise BusinessError(409, 'PAIR_ALREADY_REGISTERED', 'This rehearsal already has a pair pause')
    get_playback_opening(db, rehearsal_id)
    issues = []
    for fade_id in fade_ids:
        issue = get_admitted_fade(db, rehearsal_id, fade_id)
        if issue is None:
            raise BusinessError(404, 'FADE_NOT_FOUND', 'Playback has not admitted this fade')
        if _has_stop(db, rehearsal_id, fade_id):
            raise BusinessError(409, 'STOP_ALREADY_REGISTERED', 'A single stop already covers this fade')
        issues.append(issue)
    start_beat = first_open_beat(db, rehearsal_id)
    contributions = []
    for issue in issues:
        value = contribution_at(issue.curve, start_beat)
        if value is None:
            raise BusinessError(409, 'PAIR_INELIGIBLE', 'The first open beat has no plan for both fades')
        contributions.append(PairContribution(issue.fade_id, issue.preview_id, value))
    pair = PairPause(
        pause_id, rehearsal_id, tuple(fade_ids), start_beat, start_beat + 2,
        tuple(contributions), STOP_POLICY,
    )
    db.execute(
        'INSERT INTO pair_pauses (pause_id, rehearsal_id, document) VALUES (?, ?, ?)',
        (pause_id, rehearsal_id, encode_json(pair.to_document())),
    )
    return pair
