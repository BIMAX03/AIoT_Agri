from dataclasses import dataclass

try:
    from python_server.processing import MQTTConfig
except ModuleNotFoundError:
    from processing import MQTTConfig


@dataclass
class ControlServerConfig:
    """Cấu hình lớp server điều khiển trung tâm."""

    mqtt: MQTTConfig
    dry_run: bool = False
    dashboard_host: str = "127.0.0.1"
    dashboard_port: int = 8000
    dashboard_enabled: bool = True
    mobile_api_host: str = "0.0.0.0"
    mobile_api_port: int = 8010
    mobile_api_enabled: bool = True
    mobile_ws_host: str = "0.0.0.0"
    mobile_ws_port: int = 8011
    mobile_ws_enabled: bool = True
