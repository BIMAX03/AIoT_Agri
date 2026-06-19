try:
    from python_server.config import ControlServerConfig
    from python_server.control_server import GreenhouseControlServer
except ModuleNotFoundError:
    from config import ControlServerConfig
    from control_server import GreenhouseControlServer


def main() -> None:
    """Entry point để chạy Python control server."""

    server = GreenhouseControlServer()
    server.run()


if __name__ == "__main__":
    main()
