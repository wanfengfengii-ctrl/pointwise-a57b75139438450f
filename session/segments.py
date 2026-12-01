from dataclasses import dataclass

from service import BusinessError, json_object, text


@dataclass(frozen=True)
class ProgramSegment:
    id: str
    title: str

    def __post_init__(self):
        text(self.id, 'segment id')
        text(self.title, 'segment title')

    def to_wire(self):
        return {'id': self.id, 'title': self.title}


def validate_segments(raw):
    if not isinstance(raw, (list, tuple)) or not raw:
        raise BusinessError(400, 'INVALID_SEGMENTS', 'Supply an ordered, nonempty program')
    segments = []
    seen = set()
    for item in raw:
        if isinstance(item, ProgramSegment):
            segment = item
        else:
            fields = json_object(item)
            segment = ProgramSegment(fields.get('id'), fields.get('title'))
        if segment.id in seen:
            raise BusinessError(400, 'INVALID_SEGMENTS', 'Segment ids must be unique')
        seen.add(segment.id)
        segments.append(segment)
    return tuple(segments)
