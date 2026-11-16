"""画布重绘合并：同一轮事件里的多次 draw_idle 只落成一次整图重绘。"""

from spectra.ui.canvas_render import RenderMixin


class _FakeCanvas:
    def __init__(self):
        self.draws = 0
        self.on_draw = None

    def draw(self):
        self.draws += 1
        if self.on_draw is not None:
            callback = self.on_draw
            self.on_draw = None
            callback()


class _FakePlot(RenderMixin):
    def __init__(self):
        self._exporting = False
        self._draw_job = None
        self._in_draw_loop = False
        self._draw_again = False
        self._jobs = []
        self._next_job = 1
        self.canvas = _FakeCanvas()

    def after_idle(self, callback):
        self._jobs.append(callback)
        job = self._next_job
        self._next_job += 1
        return job

    def run_jobs(self):
        while self._jobs:
            self._jobs.pop(0)()


def test_queue_draw_coalesces_same_turn_requests():
    plot = _FakePlot()
    plot._queue_draw()
    plot._queue_draw()
    plot._queue_draw()
    assert len(plot._jobs) == 1

    plot.run_jobs()
    assert plot.canvas.draws == 1
    assert plot._draw_job is None

    plot._queue_draw()
    plot.run_jobs()
    assert plot.canvas.draws == 2


def test_queue_draw_skips_while_exporting():
    plot = _FakePlot()
    plot._exporting = True
    plot._queue_draw()
    assert plot._jobs == []


def test_draw_requested_during_draw_runs_after_current_frame():
    plot = _FakePlot()

    def request_again():
        plot._queue_draw()

    plot.canvas.on_draw = request_again
    plot._queue_draw()
    plot.run_jobs()
    assert plot.canvas.draws == 2
