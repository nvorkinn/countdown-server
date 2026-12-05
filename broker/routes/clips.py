"""A touchscreen's voice and video clips (services/clips.py): who it can send to, sending, its inbox and each clip.

The countdown-api contract's listClipRecipients, sendClip, listClips, getClipMedia, markClipHeard and deleteClip. Each
takes the device's secret, and only a paired touchscreen's (409 otherwise, as the Soloist routes); all of them answer
503 while clips are off (no MATRIX_AS_TOKEN). The tablet never talks to Matrix: the broker does, as it.
"""

from typing import TYPE_CHECKING, cast

from countdown_api.models import Clip, ClipInbox, ClipRecipients, ClipSent, ClipTablet
from flask import Blueprint, Response, current_app, jsonify, request
from werkzeug.exceptions import RequestEntityTooLarge

from broker.api_docs import ErrorBody, spec
from broker.api_docs import Response as Responses
from broker.auth import require_device_auth
from broker.clients.matrix import MatrixError
from broker.db import db
from broker.models import Device
from broker.services import clips

if TYPE_CHECKING:
    from flask.typing import ResponseReturnValue

    from broker.models import ClipKind

# spec.validate resolves a view's annotations each time it's called, and flask.typing's ResponseReturnValue only
# resolves under type checking (it names Headers and the like that way): a type alias's value is worked out only when
# asked for, so the views it guards are annotated with this.
type Answer = ResponseReturnValue

bp = Blueprint("clips", __name__, url_prefix="/api/devices/clips")

# What a send's form may come to beyond its file: the other fields, and multipart's own boundaries and headers.
FORM_OVERHEAD = 64 * 1024

# What every route answers before it looks at the clip: clips off (503), or not a paired touchscreen (409).
REFUSALS = {"HTTP_409": ErrorBody, "HTTP_503": ErrorBody}


def _refusal(device_id: str) -> ResponseReturnValue | None:
    """Return the 503 while clips are off, or the 409 for a device that isn't a paired touchscreen; else None."""
    if not clips.enabled():
        return jsonify(error="clips are switched off on this server"), 503
    if not clips.is_touchscreen(db.session.get_one(Device, device_id)):
        return jsonify(error="only a paired touchscreen sends and gets clips"), 409
    return None


@bp.get("/recipients")
@require_device_auth
@spec.validate(resp=Responses(HTTP_200=ClipRecipients, **REFUSALS))
def list_clip_recipients(device_id: str) -> Answer:
    """Answer the touchscreens a clip can be sent to (ClipRecipients): every other paired touchscreen, by name."""
    if (refusal := _refusal(device_id)) is not None:
        return refusal
    tablets = [
        ClipTablet(device_id=device.device_id, name=clips.tablet_name(device, device.device_id))
        for device in clips.recipients(device_id)
    ]
    return ClipRecipients(tablets=tablets).model_dump(mode="json"), 200


@bp.post("")
@require_device_auth
# No form=: SpecTree would read the form before the refusals and the 20 MB limit, and hands a file over as a
# FileStorage, which ClipUpload's bytes doesn't take. The view checks the form itself (clips.check).
@spec.validate(
    resp=Responses(HTTP_201=ClipSent, HTTP_400=ErrorBody, HTTP_413=ErrorBody, HTTP_502=ErrorBody, **REFUSALS)
)
def send_clip(device_id: str) -> Answer:  # noqa: PLR0911 -- an answer per failure
    """Send a clip (a multipart ClipUpload) to the touchscreens it names, and answer which (ClipSent): all, or none.

    400 for a form that isn't one (or a recipient that isn't another paired touchscreen), 413 for a file over 20 MB,
    and 502 when the homeserver can't take it, which sends it to no one.
    """
    if (refusal := _refusal(device_id)) is not None:
        return refusal
    request.max_content_length = clips.MAX_BYTES + FORM_OVERHEAD
    try:
        upload = request.files.get("file")
        form = request.form
    except RequestEntityTooLarge:
        return _too_big()
    if upload is None:
        return jsonify(error="file is the clip"), 400
    data = upload.read(clips.MAX_BYTES + 1)
    if len(data) > clips.MAX_BYTES:
        return _too_big()
    kind = form.get("kind", "")
    duration_ms = form.get("duration_ms", "")
    recipient_ids = form.getlist("recipients")
    if (error := clips.check(kind, duration_ms, data, recipient_ids)) is not None:
        return jsonify(error=error), 400
    try:
        sender = db.session.get_one(Device, device_id)
        # check() has made kind a ClipKind.
        sent_to = clips.send(sender, recipient_ids, data, cast("ClipKind", kind), int(duration_ms))
    except clips.UnknownRecipientError as error:
        return jsonify(error=f"not a tablet to send to: {', '.join(error.device_ids)}"), 400
    except MatrixError as error:
        current_app.logger.warning("Couldn't send a clip: %s", error)
        return jsonify(error="the clip couldn't be sent: try again"), 502
    return ClipSent(sent_to=sent_to).model_dump(mode="json"), 201


def _too_big() -> ResponseReturnValue:
    return jsonify(error=f"a clip is at most {clips.MAX_BYTES:,} bytes"), 413


@bp.get("")
@require_device_auth
@spec.validate(resp=Responses(HTTP_200=ClipInbox, **REFUSALS))
def list_clips(device_id: str) -> Answer:
    """Answer the touchscreen's inbox (ClipInbox): the clips it has been sent that are still there, newest first."""
    if (refusal := _refusal(device_id)) is not None:
        return refusal
    inbox = [
        Clip(
            id=clip.id,
            from_=ClipTablet(device_id=clip.sender_device_id, name=clip.sender_name),
            kind=clip.kind,
            duration_ms=clip.duration_ms,
            sent_at=clip.sent_at,
            expires_at=clip.expires_at,
            heard=clip.heard,
        )
        for clip in clips.inbox(device_id)
    ]
    return ClipInbox(clips=inbox).model_dump(mode="json"), 200


# Not under spec.validate: it streams the file from the homeserver, and SpecTree would read it all to check it.
@bp.get("/<id>/media")
@require_device_auth
def get_clip_media(device_id: str, id: str) -> ResponseReturnValue:  # noqa: A002 -- the contract's name
    """Answer a clip's file, streamed from the homeserver, as `audio/webm` or `video/webm` (it isn't marked heard).

    404 for a clip that isn't in the touchscreen's inbox, and 502 when the homeserver can't hand it over.
    """
    if (refusal := _refusal(device_id)) is not None:
        return refusal
    clip = clips.find(device_id, id)
    if clip is None:
        return jsonify(error="no such clip"), 404
    try:
        download = clips.media(clip)
    except MatrixError as error:
        current_app.logger.warning("Couldn't fetch a clip's file: %s", error)
        if error.not_found:
            return jsonify(error="no such clip"), 404
        return jsonify(error="the clip couldn't be fetched: try again"), 502
    response = Response(download.chunks, content_type=clips.content_type(clip))
    if download.content_length is not None:
        response.headers["Content-Length"] = download.content_length
    # A person's message: kept by no cache, the tablet's own included (it holds it as a Blob while it plays).
    response.headers["Cache-Control"] = "no-store"
    response.call_on_close(download.close)
    return response


@bp.post("/<id>/heard")
@require_device_auth
@spec.validate(resp=Responses(HTTP_204=None, HTTP_404=ErrorBody, **REFUSALS))
def mark_clip_heard(device_id: str, id: str) -> Answer:  # noqa: A002 -- the contract's name
    """Mark a clip in the touchscreen's inbox heard: 204, as often as it's asked, and 404 for one that isn't there."""
    if (refusal := _refusal(device_id)) is not None:
        return refusal
    if not clips.mark_heard(device_id, id):
        return jsonify(error="no such clip"), 404
    return "", 204


@bp.delete("/<id>")
@require_device_auth
@spec.validate(resp=Responses(HTTP_204=None, **REFUSALS))
def delete_clip(device_id: str, id: str) -> Answer:  # noqa: A002 -- the contract's name
    """Take a clip out of the touchscreen's inbox: 204 whether or not it was there.

    Its message and (once no inbox has it) its file go from the homeserver with the next purge (clips.purge).
    """
    if (refusal := _refusal(device_id)) is not None:
        return refusal
    clips.remove(device_id, id)
    return "", 204
