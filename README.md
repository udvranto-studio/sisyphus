# sisyphus
An autonomous agent that turns a GitHub issue into a verified pull request. It reproduces the bug with a failing test, fixes it in a Docker sandbox, and only calls an issue resolved when the tests pass with no new failures.
