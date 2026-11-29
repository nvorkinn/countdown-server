"""NRK faked for the provider's and the routes' tests: answers in psapi's shapes that make podcasts.json's example.

The catalogue's are psapi.nrk.no's own shapes (checked against it); the userdata ones (favourites, progress) are the
shapes the broker reads, which NRK doesn't publish (the favourites' checked against an account, 2026-11-29).
FakeNrk.install() puts it in place of broker.clients.nrk's calls.
"""

from typing import Any

from countdown_api import fixtures

from broker.clients import nrk
from broker.db import db
from broker.models import NrkSession

PODCASTS = fixtures.load("podcasts.json")
SHOWS = {show["id"]: show for show in PODCASTS["value"]["shows"]}
NRK_USER = "nrk-sub-1"
TOKEN = "nrk-access-token"
COOKIE = "nrk.login=1; nrk-auth-v2=session-1"


def _sizes(url: str | None) -> list[dict[str, Any]]:
    """Return a picture's sizes as NRK lists them, the 600 one being `url`."""
    if url is None:
        return []
    return [{"url": url.replace("-600", "-300"), "width": 300}, {"url": url, "width": 600}]


def catalogue(podcast_id: str) -> dict[str, Any]:
    """Return radio/catalog/podcast/<id> for one of the example's shows."""
    show = SHOWS[podcast_id]
    return {"series": {"id": podcast_id, "titles": {"title": show["title"]}, "squareImage": _sizes(show["image_url"])}}


def episodes(podcast_id: str) -> dict[str, Any]:
    """Return radio/catalog/podcast/<id>/episodes for one of the example's shows, its dates in Oslo's time."""
    show = SHOWS[podcast_id]
    return {
        "_links": {
            "progresses": [
                {"href": f"/radio/userdata/{{userId}}/progress/podcast/{podcast_id}?contentIds=x", "templated": True}
            ]
        },
        "_embedded": {
            "episodes": [
                {
                    "episodeId": episode["id"],
                    "titles": {"title": episode["title"], "subtitle": "..."},
                    "date": episode["published_at"].replace("T17:00:00+00:00", "T18:00:00+01:00"),
                    "durationInSeconds": episode["duration_s"],
                    "duration": "PT1M",
                    # An episode without its own picture has the show's.
                    "squareImage": _sizes(episode["image_url"] or show["image_url"]),
                }
                for episode in show["episodes"]
            ]
        },
    }


def progresses(podcast_id: str) -> dict[str, Any]:
    """Return the owner's progress on a show's episodes, as the example has it."""
    items = []
    for episode in SHOWS[podcast_id]["episodes"]:
        progress = episode["progress"]
        if progress is None:
            continue
        item: dict[str, Any] = {"id": f"{podcast_id}|{episode['id']}"}
        if progress["finished"]:
            item["progress"] = "finished"
        else:
            minutes, seconds = divmod(progress["position_s"], 60)
            item |= {"progress": "inProgress", "inProgress": {"time": f"PT{minutes}M{seconds}S", "percentage": 29}}
        items.append(item)
    return {"progresses": items}


FAVOURITES = {
    "favourites": [
        # As NRK answers (2026-11-29), trimmed: `id` is NRK's for the favourite, not the show's.
        {
            "_links": {
                "self": {"href": f"/radio/userdata/{NRK_USER}/favourites/podcast/dagsnytt_atten"},
                "podcasts": {"href": "/radio/catalog/podcast/dagsnytt_atten"},
            },
            "id": "a7d81f683cac07298dac2d189409e15f",
            "favouriteId": "602eb70e-161b-462e-8662-084198aabd09",
            "favouriteContentId": "dagsnytt_atten",
            "favouriteContentType": "podcast",
            "favouriteSource": "manual",
        },
        # A radio series, not a podcast: left out.
        {
            "favouriteContentType": "series",
            "_links": {"self": {"href": f"/radio/userdata/{NRK_USER}/favourites/series/lordagsrevyen"}},
        },
    ]
}

MANIFEST = {
    "id": PODCASTS["episode_id"],
    "playability": "playable",
    "playable": {
        "duration": "PT58M59S",
        "assets": [{"url": PODCASTS["playback"]["url"], "format": "MP3", "mimeType": "audio/mp3"}],
    },
}
EPISODE_PROGRESS = {
    "progress": "inProgress",
    "inProgress": {"time": "PT17M7S"},
    "reportInterval": {"notBefore": "PT5S", "interval": "PT30S"},
}


class FakeNrk:
    """NRK's calls, answering the example, and what was asked of it."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, ...]] = []
        self.puts: list[tuple[str, str, str]] = []
        self.fail: dict[str, Exception] = {}

    def _call(self, name: str, *args: str) -> None:
        self.calls.append((name, *args))
        if name in self.fail:
            raise self.fail[name]

    def favourites(self, token: str, user_id: str) -> Any:
        self._call("favourites", token, user_id)
        return FAVOURITES

    def podcast(self, podcast_id: str) -> dict[str, Any]:
        self._call("podcast", podcast_id)
        if podcast_id not in SHOWS:
            msg = "no such show"
            raise nrk.NotFoundError(msg)
        return catalogue(podcast_id)

    def episodes(self, podcast_id: str, page_size: int) -> dict[str, Any]:
        self._call("episodes", podcast_id, str(page_size))
        if podcast_id not in SHOWS:
            msg = "no such show"
            raise nrk.NotFoundError(msg)
        return episodes(podcast_id)

    def progresses(self, token: str, user_id: str, href: str) -> Any:
        self._call("progresses", token, user_id, href)
        return progresses(href.split("/progress/podcast/")[1].split("?", 1)[0])

    def manifest(self, episode_id: str) -> dict[str, Any]:
        self._call("manifest", episode_id)
        return MANIFEST

    def episode_progress(self, token: str, user_id: str, podcast_id: str, episode_id: str) -> Any:
        self._call("episode_progress", token, user_id, podcast_id, episode_id)
        return EPISODE_PROGRESS

    def put_progress(self, token: str, user_id: str, podcast_id: str, episode_id: str, position: str) -> None:
        self._call("put_progress", token, user_id, podcast_id, episode_id, position)
        self.puts.append((podcast_id, episode_id, position))

    def search(self, query: str) -> dict[str, Any]:
        self._call("search", query)
        return {
            "results": {
                "series": {
                    "results": [
                        {
                            "seriesId": "abels_taarn",
                            "type": "podcast",
                            "title": "Abels tårn",
                            "images_1_1": [{"uri": "https://gfx.nrk.no/abels-600", "width": 600}],
                        },
                        {"seriesId": "lordagsrevyen", "type": "series", "title": "Lørdagsrevyen"},
                    ]
                },
                "episodes": {"results": []},
            }
        }

    def install(self, monkeypatch) -> FakeNrk:
        """Put this in place of broker.clients.nrk's NRK calls (renewal stays unfaked)."""
        for name in (
            "favourites",
            "podcast",
            "episodes",
            "progresses",
            "manifest",
            "episode_progress",
            "put_progress",
            "search",
        ):
            monkeypatch.setattr(nrk, name, getattr(self, name))
        return self


def link(user_id: str, *, expires_at: float = 4_000_000_000) -> None:
    """Give the user's account an NRK session, as a sign-in leaves it (app context)."""
    session = db.session.get(NrkSession, user_id) or NrkSession(user_id=user_id)
    session.nrk_user_id = NRK_USER
    session.cookie = COOKIE
    session.access_token = TOKEN
    session.expires_at = expires_at
    db.session.add(session)
    db.session.commit()
