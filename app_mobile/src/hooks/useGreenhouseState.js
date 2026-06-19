import { useCallback, useEffect, useRef, useState } from "react";
import {
  DEVICE_ID,
  fetchMobileState,
  openMobileStateSocket,
} from "../api/mobileClient";

const RECONNECT_DELAY_MS = 2500;

function extractStateFromEvent(event) {
  if (event?.type === "state.snapshot" || event?.type === "state.updated") {
    // Backend cũ có thể gửi field "data", backend mới có thể gửi "state".
    // App nhận cả hai để không bị vỡ realtime khi ta refactor server.
    return event.state || event.data;
  }

  return null;
}

export function useGreenhouseState(deviceId = DEVICE_ID) {
  const reconnectTimerRef = useRef(null);
  const socketRef = useRef(null);
  const [state, setState] = useState(null);
  const [status, setStatus] = useState("loading");
  const [error, setError] = useState("");
  const [lastEventType, setLastEventType] = useState("");

  const loadSnapshot = useCallback(async () => {
    setStatus((current) => (current === "connected" ? current : "loading"));
    setError("");

    try {
      // REST dùng để lấy ảnh chụp trạng thái ban đầu khi app vừa mở.
      const snapshot = await fetchMobileState(deviceId);
      setState(snapshot);
      setStatus("connected");
    } catch (requestError) {
      setError(requestError.message);
      setStatus("error");
    }
  }, [deviceId]);

  useEffect(() => {
    let isMounted = true;

    function connectSocket() {
      if (!isMounted) {
        return;
      }

      setStatus((current) => (current === "loading" ? current : "connecting"));

      // WebSocket dùng để nhận trạng thái mới sau mỗi vòng xử lý AIoT.
      const socket = openMobileStateSocket(
        deviceId,
        (event) => {
          if (!isMounted) {
            return;
          }

          setLastEventType(event.type || "");

          const nextState = extractStateFromEvent(event);
          if (nextState) {
            setState(nextState);
            setStatus("connected");
            setError("");
          }

          if (event.type === "state.not_ready") {
            setStatus("waiting");
          }
        },
        (socketError) => {
          if (!isMounted) {
            return;
          }

          setError(socketError.message);
          setStatus("reconnecting");
        },
      );

      socket.onopen = () => {
        if (isMounted) {
          setStatus("connected");
        }
      };

      socket.onclose = () => {
        if (!isMounted) {
          return;
        }

        setStatus("reconnecting");
        reconnectTimerRef.current = setTimeout(connectSocket, RECONNECT_DELAY_MS);
      };

      socketRef.current = socket;
    }

    loadSnapshot();
    connectSocket();

    return () => {
      isMounted = false;

      if (reconnectTimerRef.current) {
        clearTimeout(reconnectTimerRef.current);
      }

      if (socketRef.current) {
        socketRef.current.close();
      }
    };
  }, [deviceId, loadSnapshot]);

  return {
    deviceId,
    error,
    lastEventType,
    reload: loadSnapshot,
    state,
    status,
  };
}
