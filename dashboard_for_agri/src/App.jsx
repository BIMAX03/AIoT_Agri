import React from "react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import dashboardVideo from "../video.mp4";
import {
  Background,
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  Handle,
  MiniMap,
  Position,
  ReactFlow,
  getBezierPath,
  useEdgesState,
  useInternalNode,
  useNodesState,
} from "@xyflow/react";
import {
  Activity,
  AlertTriangle,
  BrainCircuit,
  CircuitBoard,
  Cpu,
  Droplets,
  Fan,
  Gauge,
  Move,
  Pause,
  Play,
  Radio,
  RotateCcw,
  Save,
  Router,
  Server,
  SlidersHorizontal,
  TerminalSquare,
  Wifi,
  Zap,
} from "lucide-react";

const NODE_TYPES = {
  esp: "ESP Node",
  mqttIn: "MQTT Broker",
  processing: "Processing",
  gemini: "Gemini AI",
  fuzzy: "Fuzzy",
  mqttOut: "MQTT Out",
  fan: "Fan",
  pump: "Pump",
};

const ICONS = {
  esp: CircuitBoard,
  mqttIn: Router,
  processing: Cpu,
  gemini: BrainCircuit,
  fuzzy: SlidersHorizontal,
  mqttOut: Radio,
  fan: Fan,
  pump: Droplets,
};

const STAGE_TO_NODE = {
  "telemetry.received": "esp",
  "mqtt.ingested": "mqttIn",
  "processing.completed": "processing",
  "gemini.completed": "gemini",
  "gemini.fallback": "gemini",
  "fuzzy.completed": "fuzzy",
  "command.published": "mqttOut",
  "esp.command_applied": "esp",
  "actuator.updated": "fan",
};

const STAGE_TO_EDGE = {
  "mqtt.ingested": "esp-mqttIn",
  "processing.completed": "mqttIn-processing",
  "gemini.completed": "processing-gemini",
  "gemini.fallback": "processing-gemini",
  "fuzzy.completed": "gemini-fuzzy",
  "command.published": "fuzzy-mqttOut",
  "esp.command_applied": "mqttOut-esp",
  "actuator.updated": "esp-fan",
};

const DEVICE_ID = "GH-6657881";
const LAYOUT_STORAGE_KEY = "aiot-agri.pipeline-layout.v1";

const baseNodes = [
  makeNode("esp", "esp", 20, 210),
  makeNode("mqttIn", "mqttIn", 250, 210),
  makeNode("processing", "processing", 490, 120),
  makeNode("gemini", "gemini", 750, 60),
  makeNode("fuzzy", "fuzzy", 750, 250),
  makeNode("mqttOut", "mqttOut", 1010, 210),
  makeNode("fan", "fan", 1240, 120),
  makeNode("pump", "pump", 1240, 310),
];

const baseEdges = [
  makeEdge("esp-mqttIn", "esp", "mqttIn", "Telemetry", "telemetry"),
  makeEdge("mqttIn-processing", "mqttIn", "processing", "greenhouse/+/data", "telemetry"),
  makeEdge("processing-gemini", "processing", "gemini", "context", "ai"),
  makeEdge("gemini-fuzzy", "gemini", "fuzzy", "target + strategy", "ai"),
  makeEdge("fuzzy-mqttOut", "fuzzy", "mqttOut", "fanPWM / pump", "command"),
  makeEdge("mqttOut-esp", "mqttOut", "esp", "greenhouse/<id>/cmd", "command"),
  makeEdge("esp-fan", "esp", "fan", "PWM", "actuator"),
  makeEdge("esp-pump", "esp", "pump", "ON / OFF", "actuator"),
];

function makeNode(id, kind, x, y) {
  return {
    id,
    type: "pipelineNode",
    position: { x, y },
    data: {
      id,
      kind,
      label: NODE_TYPES[kind],
      status: "idle",
      pulse: 0,
      latencyMs: null,
      summary: {},
    },
  };
}

function makeEdge(id, source, target, label, lane) {
  return {
    id,
    type: "floating",
    source,
    target,
    label,
    data: { lane, active: false, pulseKey: 0 },
    className: `edge-${lane}`,
    style: { strokeWidth: 2 },
  };
}

function PipelineNode({ data }) {
  const Icon = ICONS[data.kind] ?? Server;
  const status = data.status ?? "idle";

  return (
    <div className={`pipeline-node node-${data.kind} status-${status}`}>
      <Handle type="target" position={Position.Left} className="flow-handle" />
      <div className="node-topline">
        <span className="node-icon">
          <Icon size={18} strokeWidth={1.8} />
        </span>
        <span className="node-status">{status}</span>
      </div>
      <div className="node-title">{data.label}</div>
      <div className="node-summary">{formatNodeSummary(data)}</div>
      <Handle type="source" position={Position.Right} className="flow-handle" />
    </div>
  );
}

function App() {
  const nodeTypes = useMemo(() => ({ pipelineNode: PipelineNode }), []);
  const edgeTypes = useMemo(() => ({ floating: FloatingEdge }), []);
  const pipelineWsUrl = import.meta.env.VITE_PIPELINE_WS_URL;
  const [nodes, setNodes, onNodesChange] = useNodesState(loadInitialNodes);
  const [edges, setEdges, onEdgesChange] = useEdgesState(baseEdges);
  const [selectedNodeId, setSelectedNodeId] = useState("processing");
  const [events, setEvents] = useState([]);
  const [latestState, setLatestState] = useState(makeInitialSystemState());
  const [isStreaming, setIsStreaming] = useState(true);
  const [streamSource, setStreamSource] = useState(pipelineWsUrl ? "WS connecting" : "Mock stream");
  const traceCounter = useRef(124);
  const latestStateRef = useRef(latestState);
  const isStreamingRef = useRef(isStreaming);

  const selectedNode = nodes.find((node) => node.id === selectedNodeId);
  const lastEvent = events[0];
  const aiRuntime = getAiRuntime(latestState, lastEvent);

  useEffect(() => {
    latestStateRef.current = latestState;
  }, [latestState]);

  useEffect(() => {
    isStreamingRef.current = isStreaming;
  }, [isStreaming]);

  const handlePipelineEvent = useCallback(
    (event) => {
      setLatestState((current) => mergeEventIntoState(current, event));
      setEvents((current) => [event, ...current].slice(0, 80));

      const activeNodeId = STAGE_TO_NODE[event.stage];
      const activeEdgeId = STAGE_TO_EDGE[event.stage];

      setNodes((current) =>
        current.map((node) => {
          const summary = summaryForNode(node.id, event);
          const isActive = node.id === activeNodeId;

          return {
            ...node,
            data: {
              ...node.data,
              status: isActive ? event.status : node.data.status === "active" ? "ok" : node.data.status,
              pulse: isActive ? node.data.pulse + 1 : node.data.pulse,
              latencyMs: isActive ? event.latency_ms : node.data.latencyMs,
              summary: summary || node.data.summary,
            },
          };
        }),
      );

      setEdges((current) =>
        current.map((edge) => ({
          ...edge,
          data: {
            ...edge.data,
            active: edge.id === activeEdgeId,
            pulseKey: edge.id === activeEdgeId ? Date.now() : edge.data?.pulseKey,
          },
          style: {
            ...edge.style,
            strokeWidth: edge.id === activeEdgeId ? 4 : 2,
          },
        })),
      );

      if (activeNodeId) {
        window.setTimeout(() => {
          setNodes((current) =>
            current.map((node) =>
              node.id === activeNodeId
                ? { ...node, data: { ...node.data, status: event.status } }
                : node,
            ),
          );
        }, 360);
      }
    },
    [setEdges, setNodes],
  );

  useEffect(() => {
    if (!pipelineWsUrl) return undefined;

    const socket = new WebSocket(pipelineWsUrl);
    setStreamSource("WS connecting");
    socket.onopen = () => setStreamSource("Live WS");
    socket.onclose = () => setStreamSource("WS closed");
    socket.onmessage = (message) => {
      if (!isStreamingRef.current) return;

      try {
        handlePipelineEvent(JSON.parse(message.data));
      } catch {
        handlePipelineEvent(makeErrorEvent("dashboard", "Invalid WebSocket event payload"));
      }
    };
    socket.onerror = () => {
      setStreamSource("WS error");
      handlePipelineEvent(makeErrorEvent("dashboard", "WebSocket connection error"));
    };
    return () => socket.close();
  }, [handlePipelineEvent, pipelineWsUrl]);

  useEffect(() => {
    if (!isStreaming || pipelineWsUrl) return undefined;

    const runTrace = () => {
      const traceId = `${DEVICE_ID}-${String(traceCounter.current++).padStart(6, "0")}`;
      const scenario = makeScenario(traceId, latestStateRef.current);

      scenario.forEach((event, index) => {
        window.setTimeout(() => handlePipelineEvent(event), index * 520);
      });
    };

    runTrace();
    const intervalId = window.setInterval(runTrace, 4300);
    return () => window.clearInterval(intervalId);
  }, [handlePipelineEvent, isStreaming, pipelineWsUrl]);

  const onNodeMouseEnter = useCallback((_, node) => {
    setSelectedNodeId(node.id);
  }, []);

  const onNodeClick = useCallback((_, node) => {
    setSelectedNodeId(node.id);
  }, []);

  const saveLayout = useCallback(() => {
    saveNodeLayout(nodes);
  }, [nodes]);

  const resetLayout = useCallback(() => {
    window.localStorage.removeItem(LAYOUT_STORAGE_KEY);
    setNodes(cloneNodes(baseNodes));
  }, [setNodes]);

  return (
    <main className="app-shell">
      {/*<video
        className="dashboard-video-bg"
        src={dashboardVideo}
        autoPlay
        muted
        loop
        playsInline
        aria-hidden="true"
      />*/}

      <header className="topbar">
        <div className="brand">
          <span className="brand-mark">
            <Activity size={20} />
          </span>
          <div>
            <h1>AIoT AGRI Pipeline Observatory</h1>
            <p>Realtime system debug map</p>
          </div>
        </div>

        <div className="status-strip">
          <StatusPill icon={Wifi} label="Stream" value={streamSource} tone="green" />
          <StatusPill icon={CircuitBoard} label="Device" value={latestState.device_id} tone="cyan" />
          <StatusPill icon={aiRuntime.icon} label="AI Route" value={aiRuntime.label} tone={aiRuntime.tone} />
          <StatusPill icon={Gauge} label="Control" value="Fuzzy Auto" tone="amber" />
          <button
            className="stream-button"
            type="button"
            onClick={() => setIsStreaming((value) => !value)}
          >
            {isStreaming ? <Pause size={16} /> : <Play size={16} />}
            {isStreaming ? "Pause stream" : "Resume stream"}
          </button>
        </div>
      </header>

      <section className="dashboard-grid">
        <div className="graph-panel">
          <div className="graph-toolbar">
            <div>
              <span>Trace</span>
              <strong>{lastEvent?.trace_id ?? "waiting"}</strong>
            </div>
            <div>
              <span>Stage</span>
              <strong>{lastEvent?.stage ?? "idle"}</strong>
            </div>
            <div>
              <span>Latency</span>
              <strong>{lastEvent?.latency_ms ?? 0} ms</strong>
            </div>
          </div>

          <div className="layout-toolbar">
            <div className="drag-hint">
              <Move size={14} />
              Drag blocks to arrange pipeline
            </div>
            <button type="button" className="layout-button" onClick={saveLayout}>
              <Save size={14} />
              Save layout
            </button>
            <button type="button" className="layout-button" onClick={resetLayout}>
              <RotateCcw size={14} />
              Reset
            </button>
          </div>

          <ReactFlow
            nodes={nodes}
            edges={edges}
            nodeTypes={nodeTypes}
            edgeTypes={edgeTypes}
            onNodesChange={onNodesChange}
            onEdgesChange={onEdgesChange}
            onNodeClick={onNodeClick}
            onNodeMouseEnter={onNodeMouseEnter}
            fitView
            fitViewOptions={{ padding: 0.12 }}
            minZoom={0.12}
            maxZoom={1.35}
            nodesDraggable
            nodesConnectable={false}
            elementsSelectable
            style={{ width: "100%", height: "100%" }}
          >
            <Background color="#1f3b4e" gap={28} size={1} />
            <Controls showInteractive={false} />
            <MiniMap pannable zoomable nodeColor={miniMapColor} maskColor="rgba(4, 12, 20, 0.7)" />
          </ReactFlow>
        </div>

        <InspectorPanel node={selectedNode} systemState={latestState} lastEvent={lastEvent} />
      </section>

      <TraceTimeline events={events} />
    </main>
  );
}

function FloatingEdge({
  id,
  source,
  target,
  label,
  markerEnd,
  style,
  data,
  className,
}) {
  const sourceNode = useInternalNode(source);
  const targetNode = useInternalNode(target);

  if (!sourceNode || !targetNode) {
    return null;
  }

  const sourcePoint = getNodeIntersection(sourceNode, targetNode);
  const targetPoint = getNodeIntersection(targetNode, sourceNode);
  const sourcePosition = getEdgePosition(sourceNode, sourcePoint);
  const targetPosition = getEdgePosition(targetNode, targetPoint);

  const [edgePath, labelX, labelY] = getBezierPath({
    sourceX: sourcePoint.x,
    sourceY: sourcePoint.y,
    sourcePosition,
    targetX: targetPoint.x,
    targetY: targetPoint.y,
    targetPosition,
  });

  const lane = data?.lane ?? "telemetry";
  const isActive = Boolean(data?.active);

  return (
    <>
      <BaseEdge
        id={id}
        path={edgePath}
        markerEnd={markerEnd}
        className={`floating-edge ${className ?? ""} ${isActive ? "edge-active" : ""}`}
        style={style}
      />
      <BaseEdge
        id={`${id}-stream`}
        path={edgePath}
        className={`edge-flow-stream edge-flow-stream-${lane} ${isActive ? "edge-flow-stream-active" : ""}`}
      />

      {isActive ? (
        <>
          <BaseEdge
            key={`${data?.pulseKey}-beam`}
            id={`${id}-beam`}
            path={edgePath}
            className={`edge-light-beam edge-light-beam-${lane}`}
          />
          <circle key={data?.pulseKey} r="5.5" className={`edge-packet edge-packet-${lane}`}>
            <animateMotion dur="0.9s" repeatCount="1" path={edgePath} fill="freeze" />
            <animate attributeName="opacity" values="1;1;0" keyTimes="0;0.72;1" dur="0.9s" fill="freeze" />
          </circle>
        </>
      ) : null}

      <EdgeLabelRenderer>
        <div
          className={`edge-label edge-label-${lane}`}
          style={{
            transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY}px)`,
          }}
        >
          {label}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}

function getNodeIntersection(sourceNode, targetNode) {
  const sourceRect = getNodeRect(sourceNode);
  const targetRect = getNodeRect(targetNode);
  const sourceCenter = getNodeCenter(sourceRect);
  const targetCenter = getNodeCenter(targetRect);
  const halfWidth = sourceRect.width / 2;
  const halfHeight = sourceRect.height / 2;
  const dx = targetCenter.x - sourceCenter.x;
  const dy = targetCenter.y - sourceCenter.y;

  if (dx === 0 && dy === 0) {
    return sourceCenter;
  }

  const scale = 1 / (Math.abs(dx) / halfWidth + Math.abs(dy) / halfHeight);

  return {
    x: sourceCenter.x + dx * scale,
    y: sourceCenter.y + dy * scale,
  };
}

function getEdgePosition(node, point) {
  const rect = getNodeRect(node);
  const distances = [
    { position: Position.Left, value: Math.abs(point.x - rect.x) },
    { position: Position.Right, value: Math.abs(point.x - (rect.x + rect.width)) },
    { position: Position.Top, value: Math.abs(point.y - rect.y) },
    { position: Position.Bottom, value: Math.abs(point.y - (rect.y + rect.height)) },
  ];

  return distances.sort((a, b) => a.value - b.value)[0].position;
}

function getNodeRect(node) {
  const position = node.internals?.positionAbsolute ?? node.positionAbsolute ?? node.position;

  return {
    x: position.x,
    y: position.y,
    width: node.measured?.width ?? node.width ?? 188,
    height: node.measured?.height ?? node.height ?? 96,
  };
}

function getNodeCenter(rect) {
  return {
    x: rect.x + rect.width / 2,
    y: rect.y + rect.height / 2,
  };
}

function loadInitialNodes() {
  if (typeof window === "undefined") return cloneNodes(baseNodes);

  try {
    const saved = JSON.parse(window.localStorage.getItem(LAYOUT_STORAGE_KEY));
    if (!saved || typeof saved !== "object") return cloneNodes(baseNodes);

    return cloneNodes(baseNodes).map((node) => ({
      ...node,
      position: saved[node.id] ?? node.position,
    }));
  } catch {
    return cloneNodes(baseNodes);
  }
}

function saveNodeLayout(nodes) {
  const layout = Object.fromEntries(
    nodes.map((node) => [
      node.id,
      {
        x: Math.round(node.position.x),
        y: Math.round(node.position.y),
      },
    ]),
  );

  window.localStorage.setItem(LAYOUT_STORAGE_KEY, JSON.stringify(layout));
}

function cloneNodes(nodes) {
  return nodes.map((node) => ({
    ...node,
    position: { ...node.position },
    data: {
      ...node.data,
      summary: { ...node.data.summary },
    },
  }));
}

function StatusPill({ icon: Icon, label, value, tone }) {
  return (
    <div className={`status-pill tone-${tone}`}>
      <Icon size={15} />
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function InspectorPanel({ node, systemState, lastEvent }) {
  const nodeId = node?.id ?? "processing";
  const details = detailsForNode(nodeId, systemState, lastEvent);

  return (
    <aside className="inspector">
      <div className="inspector-header">
        <div>
          <span>Inspector</span>
          <h2>{node?.data.label ?? "Pipeline"}</h2>
        </div>
        <TerminalSquare size={21} />
      </div>

      <div className="metric-grid">
        {details.metrics.map((metric) => (
          <div className="metric" key={metric.label}>
            <span>{metric.label}</span>
            <strong>{metric.value}</strong>
          </div>
        ))}
      </div>

      <section className="detail-section">
        <h3>Current Payload</h3>
        <JsonBlock value={details.payload} />
      </section>

      <section className="detail-section">
        <h3>Debug Notes</h3>
        <ul className="debug-list">
          {details.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      </section>
    </aside>
  );
}

function TraceTimeline({ events }) {
  return (
    <section className="trace-timeline">
      <div className="timeline-head">
        <div>
          <span>Trace Timeline</span>
          <strong>{events.length} events buffered</strong>
        </div>
        <Zap size={18} />
      </div>

      <div className="timeline-list">
        {events.slice(0, 18).map((event) => (
          <div className={`timeline-row row-${event.status}`} key={`${event.trace_id}-${event.stage}-${event.timestamp}`}>
            <span className="timeline-time">{formatTime(event.timestamp)}</span>
            <span className="timeline-stage">{event.stage}</span>
            <span className="timeline-trace">{event.trace_id}</span>
            <span className="timeline-latency">{event.latency_ms} ms</span>
          </div>
        ))}
      </div>
    </section>
  );
}

function JsonBlock({ value }) {
  return <pre className="json-block">{JSON.stringify(value, null, 2)}</pre>;
}

function makeInitialSystemState() {
  return {
    device_id: DEVICE_ID,
    aiMode: "ai",
    telemetry: {
      schema: "greenhouse.telemetry.v1",
      deviceId: DEVICE_ID,
      sensors: {
        airTempC: 32.1,
        airHumidityPct: 72.5,
        soilMoisturePct: 42.2,
        soilMoistureRaw: 670,
      },
      actuators: { fanPwm: 0, fan: false, pump: false },
      health: { wifiRssi: -51, dhtOk: true, firmware: "esp8266-greenhouse-v1.1.0" },
    },
    context: {
      greenhouse_state: {
        temperature: 32.1,
        humidity: 72.5,
        vpd: 1.317,
        soil_moisture: 42.2,
      },
      trend_analysis: {
        temp_trend: "rising",
        humidity_trend: "stable",
        vpd_trend: "rising",
      },
      stress_level: "medium",
    },
    analysis: {
      engine: "Gemini AI",
      route: "ai",
      climate_status: "hot",
      stress_level: "medium",
      reason: "Temperature is above the comfortable range",
      strategy: "increase_ventilation",
      target: { temperature: 27, humidity: 70, vpd: 1.1 },
      confidence: 0.72,
    },
    command: {
      schema: "greenhouse.command.v1",
      deviceId: DEVICE_ID,
      fanPWM: 167,
      pump: false,
    },
  };
}

function makeScenario(traceId, currentState) {
  const nextState = makeNextState(currentState);
  const useFallback = Math.random() < 0.22;
  const aiStage = useFallback ? "gemini.fallback" : "gemini.completed";
  const now = Date.now();

  return [
    event(traceId, "telemetry.received", nextState.telemetry, 0, now),
    event(traceId, "mqtt.ingested", { topic: `greenhouse/${DEVICE_ID}/data`, qos: 0 }, 2, now + 90),
    event(traceId, "processing.completed", nextState.context, 5, now + 180),
    event(
      traceId,
      aiStage,
      makeAnalysisForRoute(nextState.analysis, useFallback),
      useFallback ? 18 + Math.round(Math.random() * 22) : 780 + Math.round(Math.random() * 170),
      now + 320,
    ),
    event(traceId, "fuzzy.completed", nextState.command, 1, now + 470),
    event(traceId, "command.published", {
      topic: `greenhouse/${DEVICE_ID}/cmd`,
      payload: nextState.command,
    }, 3, now + 620),
    event(traceId, "esp.command_applied", {
      fanPWM: nextState.command.fanPWM,
      pump: nextState.command.pump,
    }, 8, now + 760),
    event(traceId, "actuator.updated", {
      fan: nextState.command.fanPWM > 0,
      fanPWM: nextState.command.fanPWM,
      pump: nextState.command.pump,
    }, 1, now + 900),
  ];
}

function makeAnalysisForRoute(analysis, useFallback) {
  if (!useFallback) {
    return {
      ...analysis,
      engine: "Gemini AI",
      route: "ai",
    };
  }

  return {
    ...analysis,
    engine: "Rule fallback",
    route: "fallback",
    confidence: Math.min(analysis.confidence, 0.58),
    reason: `${analysis.reason}. Gemini unavailable, deterministic fallback selected.`,
  };
}

function makeNextState(currentState) {
  const base = currentState.context.greenhouse_state;
  const temperature = round(base.temperature + randomBetween(-0.25, 0.35), 1);
  const humidity = round(base.humidity + randomBetween(-1.2, 1.0), 1);
  const soil = round(Math.max(25, Math.min(55, base.soil_moisture + randomBetween(-0.8, 0.5))), 1);
  const vpd = round(Math.max(0.4, Math.min(2.8, calculateVpd(temperature, humidity))), 3);
  const target = { temperature: 27, humidity: 70, vpd: 1.1 };
  const vpdError = round(vpd - target.vpd, 2);
  const hot = temperature > 31;
  const dry = humidity < 58 || vpd > 1.6;
  const strategy = vpd > 1.55 ? "reduce_vpd" : hot ? "increase_ventilation" : "maintain";
  const stress = vpd > 1.8 ? "high" : temperature > 31 ? "medium" : "low";
  const fanPWM = strategy === "maintain" ? 0 : Math.min(255, Math.max(80, Math.round(95 + Math.max(0, temperature - 27) * 16 + Math.max(0, vpdError) * 45)));
  const pump = soil < 35 && humidity < 82 && strategy === "reduce_vpd";

  return {
    device_id: DEVICE_ID,
    telemetry: {
      schema: "greenhouse.telemetry.v1",
      deviceId: DEVICE_ID,
      seq: Math.floor(Math.random() * 10000),
      uptimeMs: Math.floor(100000 + Math.random() * 40000),
      sensors: {
        airTempC: temperature,
        airHumidityPct: humidity,
        soilMoisturePct: soil,
        soilMoistureRaw: Math.round(740 - soil * 1.7),
      },
      actuators: {
        fanPwm: currentState.command.fanPWM,
        fan: currentState.command.fanPWM > 0,
        pump: currentState.command.pump,
      },
      health: {
        wifiRssi: Math.round(-51 + randomBetween(-3, 2)),
        dhtOk: true,
        firmware: "esp8266-greenhouse-v1.1.0",
      },
    },
    context: {
      greenhouse_state: {
        temperature,
        humidity,
        vpd,
        soil_moisture: soil,
      },
      trend_analysis: {
        temp_trend: temperature > base.temperature ? "rising" : "stable",
        humidity_trend: humidity < base.humidity ? "falling" : "stable",
        vpd_trend: vpd > base.vpd ? "rising" : "stable",
      },
      stress_level: stress,
    },
    analysis: {
      engine: "Gemini AI",
      route: "ai",
      climate_status: hot && dry ? "hot_and_dry" : hot ? "hot" : "optimal",
      stress_level: stress,
      reason: hot ? "Temperature is above the comfortable range" : "Climate is within the preferred greenhouse range",
      strategy,
      target,
      confidence: strategy === "maintain" ? 0.66 : 0.78,
    },
    command: {
      schema: "greenhouse.command.v1",
      deviceId: DEVICE_ID,
      fanPWM,
      pump,
      reason: `strategy=${strategy}, stress=${stress}, vpd_error=${vpdError.toFixed(2)}`,
    },
  };
}

function event(traceId, stage, output, latencyMs, timestamp) {
  return {
    trace_id: traceId,
    timestamp: new Date(timestamp).toISOString(),
    stage,
    device_id: DEVICE_ID,
    input: {},
    output,
    latency_ms: latencyMs,
    status: stage.includes("fallback") ? "warning" : "ok",
  };
}

function makeErrorEvent(source, message) {
  return {
    trace_id: `${source}-${Date.now()}`,
    timestamp: new Date().toISOString(),
    stage: "error",
    device_id: DEVICE_ID,
    input: {},
    output: { message },
    latency_ms: 0,
    status: "error",
  };
}

function mergeEventIntoState(current, event) {
  if (event.stage === "telemetry.received") {
    return { ...current, telemetry: event.output, device_id: event.device_id };
  }
  if (event.stage === "processing.completed") {
    return { ...current, context: event.output };
  }
  if (event.stage === "gemini.completed" || event.stage === "gemini.fallback") {
    return {
      ...current,
      aiMode: event.stage === "gemini.fallback" || event.output?.route === "fallback" ? "fallback" : "ai",
      analysis: event.output,
    };
  }
  if (event.stage === "fuzzy.completed" || event.stage === "command.published") {
    const payload = event.output?.payload ?? event.output;
    return { ...current, command: { ...current.command, ...payload } };
  }
  if (event.stage === "actuator.updated") {
    return {
      ...current,
      telemetry: {
        ...current.telemetry,
        actuators: {
          fanPwm: event.output.fanPWM,
          fan: event.output.fan,
          pump: event.output.pump,
        },
      },
    };
  }

  return current;
}

function summaryForNode(nodeId, event) {
  if (nodeId === "esp" && event.stage === "telemetry.received") {
    return {
      temp: `${event.output.sensors.airTempC}°C`,
      rssi: `${event.output.health.wifiRssi} dBm`,
    };
  }
  if (nodeId === "processing" && event.stage === "processing.completed") {
    return {
      vpd: `${event.output.greenhouse_state.vpd} kPa`,
      stress: event.output.stress_level,
    };
  }
  if (nodeId === "gemini" && (event.stage === "gemini.completed" || event.stage === "gemini.fallback")) {
    return {
      route: event.stage === "gemini.fallback" ? "fallback" : "ai",
      strategy: event.output.strategy,
      confidence: `${Math.round(event.output.confidence * 100)}%`,
    };
  }
  if (nodeId === "fuzzy" && event.stage === "fuzzy.completed") {
    return {
      fanPWM: event.output.fanPWM,
      pump: event.output.pump ? "ON" : "OFF",
    };
  }
  if (nodeId === "mqttOut" && event.stage === "command.published") {
    return {
      topic: `.../${DEVICE_ID}/cmd`,
      qos: "1",
    };
  }
  if (nodeId === "fan" && event.stage === "actuator.updated") {
    return { pwm: event.output.fanPWM };
  }
  if (nodeId === "pump" && event.stage === "actuator.updated") {
    return { state: event.output.pump ? "ON" : "OFF" };
  }
  return null;
}

function formatNodeSummary(data) {
  const entries = Object.entries(data.summary ?? {});
  if (!entries.length) return data.latencyMs == null ? "waiting for event" : `${data.latencyMs} ms`;

  return entries.map(([key, value]) => `${key}: ${value}`).join("  ·  ");
}

function detailsForNode(nodeId, state, lastEvent) {
  const metrics = [];
  const notes = [];
  let payload = {};

  if (nodeId === "esp") {
    payload = state.telemetry;
    metrics.push(
      { label: "Device", value: state.device_id },
      { label: "RSSI", value: `${state.telemetry.health.wifiRssi} dBm` },
      { label: "Firmware", value: state.telemetry.health.firmware },
      { label: "Last stage", value: lastEvent?.stage ?? "idle" },
    );
    notes.push("ESP publishes telemetry and receives command on its own device topic.");
    notes.push("Actuator state here is what the node reported back, not just what server requested.");
  } else if (nodeId === "mqttIn" || nodeId === "mqttOut") {
    payload = nodeId === "mqttIn"
      ? { subscribe: "greenhouse/+/data", last_payload: state.telemetry }
      : { publish: `greenhouse/${state.device_id}/cmd`, last_payload: state.command };
    metrics.push(
      { label: "Broker", value: "broker.hivemq.com:1883" },
      { label: "Direction", value: nodeId === "mqttIn" ? "telemetry in" : "command out" },
      { label: "QoS", value: nodeId === "mqttIn" ? "0" : "1" },
    );
    notes.push("MQTT isolates the ESP from Python processing latency.");
    notes.push("Command payload must match greenhouse.command.v1 from main.cpp.");
  } else if (nodeId === "processing") {
    payload = state.context;
    metrics.push(
      { label: "VPD", value: `${state.context.greenhouse_state.vpd} kPa` },
      { label: "Stress", value: state.context.stress_level },
      { label: "Trend", value: state.context.trend_analysis.vpd_trend },
    );
    notes.push("Processing normalizes raw telemetry and calculates VPD before AI sees the data.");
    notes.push("Trend needs multiple samples, so early traces may show unknown.");
  } else if (nodeId === "gemini") {
    payload = state.analysis;
    metrics.push(
      { label: "Route", value: state.aiMode === "fallback" ? "Fallback" : "AI" },
      { label: "Engine", value: state.analysis.engine ?? "Gemini AI" },
      { label: "Strategy", value: state.analysis.strategy },
      { label: "Confidence", value: `${Math.round(state.analysis.confidence * 100)}%` },
    );
    notes.push("Gemini proposes target climate and high-level strategy only.");
    notes.push("It is blocked from outputting fan, pump, relay, or PWM commands.");
  } else if (nodeId === "fuzzy") {
    payload = {
      input_context: state.context.greenhouse_state,
      input_analysis: state.analysis,
      output_command: state.command,
    };
    metrics.push(
      { label: "fanPWM", value: state.command.fanPWM },
      { label: "Pump", value: state.command.pump ? "ON" : "OFF" },
      { label: "Reason", value: state.command.reason ?? "published command" },
    );
    notes.push("FuzzyController converts target error into actual actuator command.");
    notes.push("Soil and humidity safety gates can prevent pump ON even when VPD is high.");
  } else {
    const isFan = nodeId === "fan";
    payload = state.telemetry.actuators;
    metrics.push(
      { label: "State", value: isFan ? (state.command.fanPWM > 0 ? "ON" : "OFF") : state.command.pump ? "ON" : "OFF" },
      { label: isFan ? "PWM" : "Pump", value: isFan ? state.command.fanPWM : state.command.pump ? "ON" : "OFF" },
      { label: "Source", value: "FuzzyController" },
    );
    notes.push("This is the final physical side of the pipeline.");
    notes.push("ESP firmware still applies local safety timeout.");
  }

  return { metrics, payload, notes };
}

function miniMapColor(node) {
  const colors = {
    esp: "#2dd4bf",
    mqttIn: "#7dd3fc",
    processing: "#22c55e",
    gemini: "#34d399",
    fuzzy: "#f59e0b",
    mqttOut: "#16a34a",
    fan: "#bbf7d0",
    pump: "#67e8f9",
  };
  return colors[node.data.kind] ?? "#94a3b8";
}

function getAiRuntime(state, lastEvent) {
  const isFallback =
    state.aiMode === "fallback" ||
    lastEvent?.stage === "gemini.fallback" ||
    state.analysis?.route === "fallback";

  return isFallback
    ? { icon: AlertTriangle, label: "Fallback rules", tone: "amber" }
    : { icon: BrainCircuit, label: "Gemini AI", tone: "green" };
}

function calculateVpd(tempC, humidity) {
  const svp = 0.6108 * Math.exp((17.27 * tempC) / (tempC + 237.3));
  return svp * (1 - humidity / 100);
}

function randomBetween(min, max) {
  return min + Math.random() * (max - min);
}

function round(value, digits) {
  const factor = 10 ** digits;
  return Math.round(value * factor) / factor;
}

function formatTime(timestamp) {
  return new Intl.DateTimeFormat("en-GB", {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
  }).format(new Date(timestamp));
}

export default App;
