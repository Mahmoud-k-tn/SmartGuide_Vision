# main.py -- SmartGuide Pi entry point
#
# Launches in parallel:
#   * the WebSocket server (phone <-> Pi bridge)
#   * the obstacle tracker (continuous YOLOv8 inference)
#
# The monument detector runs on-demand: it is triggered when the phone
# sends a `start_detection` message after the user enters the 5 m radius
# of a campus waypoint. websocket_server holds a reference to the camera
# so it can spawn the detector with the same hardware handle.

import asyncio
import signal

from core.websocket_server import set_camera, start_server
from vision.camera import Camera
from vision.obstacle_tracker import ObstacleTracker


async def _run_obstacle_tracker(camera: Camera) -> None:
    tracker = ObstacleTracker()
    await tracker.run(camera)


async def main() -> None:
    print('[Main] SmartGuide Pi booting...')

    camera = Camera()
    set_camera(camera)

    try:
        await asyncio.gather(
            start_server(),
            _run_obstacle_tracker(camera),
        )
    except asyncio.CancelledError:
        pass
    finally:
        camera.release()
        print('[Main] Shutdown complete.')


def _install_signal_handlers(loop: asyncio.AbstractEventLoop) -> None:
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _shutdown, loop)
        except NotImplementedError:
            # Windows does not support add_signal_handler -- fall back to
            # the default KeyboardInterrupt path.
            pass


def _shutdown(loop: asyncio.AbstractEventLoop) -> None:
    print('[Main] Signal received -- cancelling tasks')
    for task in asyncio.all_tasks(loop):
        task.cancel()


if __name__ == '__main__':
    try:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        _install_signal_handlers(loop)
        loop.run_until_complete(main())
    except KeyboardInterrupt:
        print('[Main] Interrupted by user')
