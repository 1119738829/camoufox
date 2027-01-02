# A connection phase that is over when the request starts is reported as -1.
#
# Page.navigate pre-connects, so the lookup and the connection can be done before
# the request exists. NetworkObserver reports such a phase as a reused
# connection's, but it left out a phase that ended in the very microsecond the
# request started: that one reached request.timing as 0, which is neither "not
# measured" (-1) nor a time. It hits about one navigation in a hundred.

from playwright.async_api import Page

from tests.server import Server, TestServerRequest

PHASES = (
    "domainLookupStart",
    "domainLookupEnd",
    "connectStart",
    "secureConnectionStart",
    "connectEnd",
)


async def test_no_connection_phase_is_zero(page: Page, server: Server) -> None:
    def handler(request: TestServerRequest) -> None:
        request.setHeader("connection", "close")  # every navigation connects again
        request.finish()

    server.set_route("/timing", handler)
    zeros = []
    for load in range(1000):
        response = await page.goto(f"{server.PREFIX}/timing?{load}")
        assert response is not None
        timing = response.request.timing
        zeros += [(load, phase) for phase in PHASES if timing[phase] == 0]  # type: ignore[literal-required]
    assert zeros == []
