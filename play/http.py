import argparse

from desk import notes
from desk.adjustment import adjust
from desk.listenback import excerpt_frames
from desk.markers import mark_frame
from planning.issue import IssuedFade
from play import admission, holds, levels, output, pair
from review import close
from review.readback import read_review
from service import (
    BusinessError, JsonHandler, LocalServer, initialize_database, integer,
    query_integer, run_server, text, transaction, unknown_route,
)
from session.config import RehearsalConfig


class PlaybackHandler(JsonHandler):
    def do_POST(self):
        self.dispatch(self._post, post=True)

    def do_GET(self):
        self.dispatch(self._get, post=False)

    def _post(self, route, body):
        if route not in (
            '/opening', '/issue', '/stop', '/pause-pair', '/tick', '/adjust', '/mark', '/close',
        ):
            return unknown_route()
        rehearsal_id = text(body.get('rehearsal_id'), 'rehearsal_id')
        with transaction(self.server.db_path, write=True) as db:
            if route == '/opening':
                record = admission.accept_opening(db, RehearsalConfig.from_wire(body))
            elif route == '/issue':
                record = admission.accept_issue(db, IssuedFade.from_wire(body))
            elif route == '/stop':
                record = holds.freeze_fade(
                    db, rehearsal_id, text(body.get('fade_id'), 'fade_id'),
                    text(body.get('stop_id'), 'stop_id'), output.next_beat,
                )
            elif route == '/pause-pair':
                fade_ids = pair_fade_ids(body.get('fade_ids'))
                record = pair.accept_pair_pause(
                    db, rehearsal_id, text(body.get('pause_id'), 'pause_id'), fade_ids,
                )
            elif route == '/tick':
                record = output.emit_tick(db, rehearsal_id, integer(body.get('beat'), 'beat', minimum=1))
            elif route == '/adjust':
                record = adjust(db, rehearsal_id, body.get('level'))
            elif route == '/mark':
                note, frame = mark_frame(db, rehearsal_id, body.get('beat'), body.get('text'))
                return 200, {'note': note.to_wire(), 'frame': frame.to_wire()}
            else:
                record = close.close_rehearsal(db, rehearsal_id, text(body.get('close_id'), 'close_id'))
            return 200, record.to_wire()

    def _get(self, route, query):
        if route not in ('/stop', '/pause-pair', '/excerpt', '/read'):
            return unknown_route()
        with transaction(self.server.db_path) as db:
            if route == '/stop':
                stop_id = text(query.get('stop_id'), 'stop_id')
                receipt = holds.read_stop_receipt(db, stop_id)
                if receipt is None:
                    raise BusinessError(404, 'STOP_NOT_FOUND', 'Playback has no receipt for this id')
                return 200, receipt.to_wire()
            if route == '/pause-pair':
                pause_id = text(query.get('pause_id'), 'pause_id')
                record = pair.get_pair_pause(db, pause_id)
                if record is None:
                    raise BusinessError(404, 'PAUSE_NOT_FOUND', 'Playback has no pair pause with this id')
                return 200, record.to_wire()
            if route == '/read':
                return 200, read_review(db, text(query.get('close_id'), 'close_id')).to_wire()
            rehearsal_id = text(query.get('rehearsal_id'), 'rehearsal_id')
            frames = excerpt_frames(
                db, rehearsal_id, query_integer(query, 'start_beat'), query_integer(query, 'end_beat'),
            )
            return 200, {'rehearsal_id': rehearsal_id, 'frames': [frame.to_wire() for frame in frames]}


def pair_fade_ids(raw):
    if not isinstance(raw, list) or len(raw) != 2:
        raise BusinessError(400, 'INVALID_INPUT', 'fade_ids must be two fade ids')
    first, second = (text(item, 'fade_id') for item in raw)
    if first == second:
        raise BusinessError(400, 'INVALID_INPUT', 'fade_ids must be two different fades')
    return (first, second)


def serve_playback(db_path, port=0):
    initialize_database(
        db_path, admission.OPENING_SCHEMA, admission.ISSUE_SCHEMA, levels.SCHEMA,
        holds.SCHEMA, holds.SCHEDULED_SCHEMA, output.SCHEMA, notes.SCHEMA,
        pair.SCHEMA, close.SCHEMA,
    )
    return LocalServer(port, PlaybackHandler, db_path)


def main():
    parser = argparse.ArgumentParser(description='Run the rehearsal playback desk')
    parser.add_argument('--db', required=True)
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    run_server(serve_playback(args.db, args.port), 'playback')


if __name__ == '__main__':
    main()
