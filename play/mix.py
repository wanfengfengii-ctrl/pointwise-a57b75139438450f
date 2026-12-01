from dataclasses import dataclass
from fractions import Fraction

from planning.curve import contribution_at, decode_fraction, encode_fraction
from play.admission import list_admitted_fades
from play.holds import get_hold
from play.levels import ManualLevel, get_level_for_beat


@dataclass(frozen=True)
class FrameContribution:
    fade_id: str
    preview_id: int
    value: Fraction
    source: dict

    def to_wire(self):
        return {
            'fade_id': self.fade_id, 'preview_id': self.preview_id,
            'value': encode_fraction(self.value), 'source': self.source,
        }

    @classmethod
    def from_wire(cls, data):
        return cls(data['fade_id'], data['preview_id'], decode_fraction(data['value']), data['source'])


@dataclass(frozen=True)
class FrameMix:
    total: Fraction
    manual: ManualLevel
    contributions: tuple[FrameContribution, ...]

    def to_wire(self):
        return {
            'total': encode_fraction(self.total),
            'manual_level': self.manual.level,
            'manual_source': self.manual.source(),
            'contributions': [item.to_wire() for item in self.contributions],
        }

    @classmethod
    def from_wire(cls, data):
        source = data['manual_source']
        manual = ManualLevel(data['manual_level'], source['effective_beat'], source['adjustment_id'])
        contributions = tuple(FrameContribution.from_wire(item) for item in data['contributions'])
        return cls(decode_fraction(data['total']), manual, contributions)


def mix_beat(db, rehearsal_id, beat):
    contributions = []
    for issue in list_admitted_fades(db, rehearsal_id):
        hold = get_hold(db, rehearsal_id, issue.fade_id)
        if hold is not None and hold.beat <= beat:
            value, source = hold.contribution, hold.provenance()
        else:
            value, source = contribution_at(issue.curve, beat), {'kind': 'plan'}
        if value is not None:
            contributions.append(FrameContribution(issue.fade_id, issue.preview_id, value, source))
    manual = get_level_for_beat(db, rehearsal_id, beat)
    total = sum((entry.value for entry in contributions), Fraction(manual.level))
    return FrameMix(total, manual, tuple(contributions))
