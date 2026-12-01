from dataclasses import dataclass
from fractions import Fraction

from service import BusinessError, integer, json_object


@dataclass(frozen=True)
class LinearFade:
    start_beat: int
    end_beat: int
    start_level: int
    end_level: int

    def __post_init__(self):
        integer(self.start_beat, 'start_beat', minimum=1)
        integer(self.end_beat, 'end_beat', minimum=1)
        integer(self.start_level, 'start_level')
        integer(self.end_level, 'end_level')
        if self.start_beat > self.end_beat:
            raise BusinessError(400, 'REVERSED_SPAN', 'Start beat is after end beat')

    @classmethod
    def from_wire(cls, data):
        data = json_object(data)
        return cls(
            data.get('start_beat'), data.get('end_beat'),
            data.get('start_level'), data.get('end_level'),
        )

    def to_wire(self):
        return {
            'start_beat': self.start_beat,
            'end_beat': self.end_beat,
            'start_level': self.start_level,
            'end_level': self.end_level,
        }


def contribution_at(fade, beat):
    if beat < fade.start_beat or beat > fade.end_beat:
        return None
    if fade.start_beat == fade.end_beat:
        return Fraction(fade.end_level)
    steps = fade.end_beat - fade.start_beat
    offset = beat - fade.start_beat
    return fade.start_level + Fraction((fade.end_level - fade.start_level) * offset, steps)


def encode_fraction(value):
    fraction = Fraction(value)
    return {'numerator': fraction.numerator, 'denominator': fraction.denominator}


def decode_fraction(data):
    data = json_object(data)
    numerator = data.get('numerator')
    denominator = data.get('denominator')
    if type(numerator) is not int or type(denominator) is not int or denominator <= 0:
        raise BusinessError(400, 'INVALID_FRACTION', 'Expected an integer fraction with positive denominator')
    return Fraction(numerator, denominator)
