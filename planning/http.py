import argparse

from planning import issue, pair, preview, receipts
from planning.curve import LinearFade
from planning.delivery import PlaybackClient, PlaybackUnavailable
from planning.stop import query_stop, submit_stop
from service import (
    BusinessError, JsonHandler, LocalServer, initialize_database, integer,
    query_integer, run_server, text, transaction, unknown_route,
)
from session import config
from session.opening import open_rehearsal
from session.seed import seed_rehearsal


class ControlHandler(JsonHandler):
    def do_POST(self):
        self.dispatch(self._post, post=True)

    def do_GET(self):
        self.dispatch(self._get, post=False)

    def _post(self, route, body):
        path = self.server.db_path
        playback = self.server.playback
        if route not in ('/seed', '/config', '/open', '/preview', '/issue', '/stop', '/pause-pair'):
            return unknown_route()
        rehearsal_id = text(body.get('rehearsal_id'), 'rehearsal_id')
        if route == '/stop':
            record = submit_stop(
                path, playback, rehearsal_id, text(body.get('fade_id'), 'fade_id'),
                text(body.get('stop_id'), 'stop_id'),
            )
            return (200 if record.confirmed() else 202), record.to_wire()
        if route == '/pause-pair':
            record = pair.submit_pair(
                path, playback, rehearsal_id, text(body.get('pause_id'), 'pause_id'),
                pair_request_fade_ids(body.get('fade_ids')),
            )
            return (200 if record.settled() else 202), record.to_wire()
        if route == '/open':
            with transaction(path, write=True) as db:
                opening = open_rehearsal(db, config.RehearsalConfig.from_wire(body))
            return self._deliver(opening, playback.send_opening, 'open')
        if route == '/issue':
            with transaction(path, write=True) as db:
                plan = issue.issue_fade(
                    db, rehearsal_id, text(body.get('fade_id'), 'fade_id'),
                    integer(body.get('preview_id'), 'preview_id', minimum=1),
                )
            return self._deliver(plan, playback.send_issue, 'issued')
        if route == '/preview':
            curve = LinearFade.from_wire(body)
            with transaction(path, write=True) as db:
                sample = preview.create_preview(db, rehearsal_id, curve)
            return 200, sample.to_wire()
        with transaction(path, write=True) as db:
            if route == '/seed':
                saved = seed_rehearsal(db, rehearsal_id)
            else:
                saved = config.save_draft_config(db, config.RehearsalConfig.from_wire(body))
        return 200, saved.to_wire()

    def _get(self, route, query):
        path = self.server.db_path
        if route == '/stop':
            record = query_stop(path, self.server.playback, text(query.get('stop_id'), 'stop_id'))
            return (200 if record.confirmed() else 202), record.to_wire()
        if route == '/pause-pair':
            record = pair.query_pair(path, self.server.playback, text(query.get('pause_id'), 'pause_id'))
            return (200 if record.settled() else 202), record.to_wire()
        if route not in ('/config', '/preview'):
            return unknown_route()
        rehearsal_id = text(query.get('rehearsal_id'), 'rehearsal_id')
        with transaction(path) as db:
            if route == '/preview':
                result = preview.load_preview(db, rehearsal_id, query_integer(query, 'preview_id'))
            else:
                result = config.load_config(db, rehearsal_id)
                if result is None:
                    raise BusinessError(404, 'CONFIG_NOT_FOUND', 'Unknown rehearsal configuration')
        return 200, result.to_wire()

    def _deliver(self, record, send, status):
        original = record.to_wire()
        try:
            accepted = send(record)
        except PlaybackUnavailable:
            accepted = None
        except BusinessError as exc:
            if exc.code != 'REHEARSAL_NOT_OPEN' or status != 'issued':
                raise
            accepted = None
        if accepted != original:
            return 202, {**original, 'status': 'pending'}
        return 200, {**original, 'status': status}


class ControlServer(LocalServer):
    def __init__(self, port, db_path, playback):
        super().__init__(port, ControlHandler, db_path)
        self.playback = playback


def pair_request_fade_ids(raw):
    if not isinstance(raw, list) or len(raw) != 2:
        raise BusinessError(400, 'INVALID_INPUT', 'fade_ids must be two fade ids')
    first, second = (text(item, 'fade_id') for item in raw)
    if first == second:
        raise BusinessError(400, 'INVALID_INPUT', 'fade_ids must be two different fades')
    return (first, second)


def serve_control(db_path, playback_url, port=0):
    playback = PlaybackClient(playback_url)
    initialize_database(
        db_path, config.SCHEMA, preview.SCHEMA, issue.SCHEMA, receipts.SCHEMA,
        pair.SCHEMA,
    )
    return ControlServer(port, db_path, playback)


def main():
    parser = argparse.ArgumentParser(description='Run the rehearsal control console')
    parser.add_argument('--db', required=True)
    parser.add_argument('--playback-url', required=True)
    parser.add_argument('--port', type=int, default=0)
    args = parser.parse_args()
    run_server(serve_control(args.db, args.playback_url, args.port), 'control')


if __name__ == '__main__':
    main()
