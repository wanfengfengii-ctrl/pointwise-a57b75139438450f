from review.close import load_closeout
from service import BusinessError


def read_review(db, close_id):
    original = load_closeout(db, close_id)
    if original is None:
        raise BusinessError(404, 'CLOSE_NOT_FOUND', 'No frozen review with this close id')
    return original
