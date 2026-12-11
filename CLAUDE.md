# Notes for coding agents

## New routes in the contract

The broker serves every route in countdown-api's contract (`vendor/countdown-api`): `tests/test_api_contract.py`
fails while the contract has a route the broker doesn't serve.

When countdown-api's main gains a route, its push opens or updates the bump PR here, on `chore/bump-countdown-api`, and
that test fails on it. Implement the new routes on that branch, in that PR, so the bump and the routes land together:
don't open a separate PR for them, and don't leave the bump PR red waiting for one. The bump workflow keeps commits
added to its branch by hand (it merges main in, never rebases). It writes the PR's description only when it opens the
PR, so add a section to it saying what the routes do; later runs list the countdown-api commits they bring in PR
comments and leave the description alone.
