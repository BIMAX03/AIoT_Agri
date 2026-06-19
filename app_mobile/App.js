import { useEffect, useState } from "react";
import { Ionicons } from "@expo/vector-icons";
import { LinearGradient } from "expo-linear-gradient";
import { StatusBar } from "expo-status-bar";
import {
  ActivityIndicator,
  Alert,
  Pressable,
  SafeAreaView,
  ScrollView,
  StyleSheet,
  Switch,
  Text,
  View,
} from "react-native";
import { sendMobileCommand, updateMobileMode } from "./src/api/mobileClient";
import { useGreenhouseState } from "./src/hooks/useGreenhouseState";

const colors = {
  background: "#f4f7f2",
  surface: "#ffffff",
  surfaceMuted: "#edf4ee",
  inkSoft: "#f7fbf8",
  panel: "#ffffff",
  panelStrong: "#e8f4eb",
  border: "#d9e5dc",
  borderStrong: "#9fcfb0",
  text: "#16251b",
  muted: "#64766b",
  green: "#1f8f4d",
  greenDark: "#146238",
  greenSoft: "#e1f3e7",
  cyan: "#24798c",
  yellow: "#a16207",
  danger: "#c2414b",
  onPrimary: "#ffffff",
};

function formatValue(value, suffix = "") {
  if (value === null || value === undefined || value === "") {
    return "--";
  }

  return `${value}${suffix}`;
}

function clampFanPwm(value) {
  return Math.max(0, Math.min(255, value));
}

function statusLabel(status) {
  const labels = {
    connected: "Realtime",
    connecting: "Đang nối",
    loading: "Đang tải",
    waiting: "Chờ dữ liệu",
    reconnecting: "Nối lại",
    error: "Lỗi",
  };

  return labels[status] || status;
}

function StatusPill({ status }) {
  const isLive = status === "connected";

  return (
    <View style={[styles.statusPill, isLive && styles.statusPillLive]}>
      <View style={[styles.statusDot, isLive && styles.statusDotLive]} />
      <Text style={styles.statusText}>{statusLabel(status)}</Text>
    </View>
  );
}

function TinyChip({ icon, label, tone = "green" }) {
  const isWarm = tone === "warm";

  return (
    <View style={[styles.tinyChip, isWarm && styles.tinyChipWarm]}>
      <Ionicons
        name={icon}
        size={13}
        color={isWarm ? colors.yellow : colors.greenDark}
      />
      <Text style={[styles.tinyChipText, isWarm && styles.tinyChipTextWarm]}>
        {label}
      </Text>
    </View>
  );
}

function MetricCard({ label, value, tone = "green" }) {
  const toneStyle = tone === "cyan" ? styles.metricCyan : styles.metricGreen;

  return (
    <View style={styles.metricCard}>
      <Text style={styles.metricLabel}>{label}</Text>
      <Text style={[styles.metricValue, toneStyle]}>{value}</Text>
    </View>
  );
}

function Section({ title, icon, children }) {
  return (
    <View style={styles.section}>
      <View style={styles.sectionHeader}>
        <Ionicons name={icon} size={17} color={colors.greenDark} />
        <Text style={styles.sectionTitle}>{title}</Text>
      </View>
      {children}
    </View>
  );
}

function ActuatorRow({ label, value, active }) {
  return (
    <View style={styles.actuatorRow}>
      <View style={styles.actuatorTitleWrap}>
        <View style={[styles.actuatorIndicator, active && styles.actuatorIndicatorActive]} />
        <Text style={styles.actuatorLabel}>{label}</Text>
      </View>
      <Text style={[styles.actuatorValue, active && styles.actuatorValueActive]}>
        {value}
      </Text>
    </View>
  );
}

function ModeButton({ active, disabled, label, onPress }) {
  return (
    <Pressable
      disabled={disabled}
      onPress={onPress}
      style={[
        styles.modeButton,
        active && styles.modeButtonActive,
        disabled && styles.buttonDisabled,
      ]}
    >
      <Text style={[styles.modeButtonText, active && styles.modeButtonTextActive]}>
        {label}
      </Text>
    </Pressable>
  );
}

function FanStepButton({ disabled, icon, onPress }) {
  return (
    <Pressable
      disabled={disabled}
      onPress={onPress}
      style={[styles.stepButton, disabled && styles.buttonDisabled]}
    >
      <Ionicons name={icon} size={18} color={colors.greenDark} />
    </Pressable>
  );
}

export default function App() {
  const { deviceId, error, lastEventType, reload, state, status } =
    useGreenhouseState();
  const [draftFanPwm, setDraftFanPwm] = useState(0);
  const [draftPump, setDraftPump] = useState(false);
  const [pendingAction, setPendingAction] = useState("");
  const [actionError, setActionError] = useState("");
  const [actionMessage, setActionMessage] = useState("");

  const climate = state?.climate || {};
  const ai = state?.ai || {};
  const actuators = state?.actuators || {};
  const mode = state?.mode || {};
  const connection = state?.connection || {};
  const isBusy = Boolean(pendingAction);
  const isPaused = mode.value === "paused";
  const canSendCommand = Boolean(state) && !isBusy && !isPaused;

  useEffect(() => {
    // Khi backend gửi state mới, form thủ công cũng bám theo trạng thái thật.
    // Nhờ vậy người dùng không gửi nhầm một giá trị cũ sau khi AI vừa cập nhật.
    setDraftFanPwm(actuators.fanPwm || 0);
    setDraftPump(Boolean(actuators.pumpOn));
  }, [actuators.fanPwm, actuators.pumpOn]);

  async function changeMode(nextMode) {
    const labels = {
      auto: "Tự động",
      manual: "Thủ công",
      paused: "Tạm dừng an toàn",
    };

    Alert.alert(
      "Xác nhận đổi chế độ",
      `Chuyển hệ thống sang chế độ ${labels[nextMode]}?`,
      [
        { text: "Hủy", style: "cancel" },
        {
          text: "Đồng ý",
          onPress: async () => {
            setPendingAction(`mode:${nextMode}`);
            setActionError("");
            setActionMessage("");

            try {
              const result = await updateMobileMode(deviceId, nextMode);
              setActionMessage(result.message || "Đã đổi chế độ.");
              await reload();
            } catch (requestError) {
              setActionError(requestError.message);
            } finally {
              setPendingAction("");
            }
          },
        },
      ],
    );
  }

  async function submitManualCommand() {
    Alert.alert(
      "Xác nhận gửi lệnh",
      `Gửi quạt PWM ${draftFanPwm} và bơm ${draftPump ? "BẬT" : "TẮT"}?`,
      [
        { text: "Hủy", style: "cancel" },
        {
          text: "Gửi lệnh",
          onPress: async () => {
            setPendingAction("command");
            setActionError("");
            setActionMessage("");

            try {
              // Backend sẽ tự chuyển mode sang manual khi command hợp lệ.
              const result = await sendMobileCommand(deviceId, {
                fanPWM: draftFanPwm,
                pump: draftPump,
              });
              setActionMessage(result.message || "Đã gửi lệnh thủ công.");
              await reload();
            } catch (requestError) {
              setActionError(requestError.message);
            } finally {
              setPendingAction("");
            }
          },
        },
      ],
    );
  }

  return (
    <SafeAreaView style={styles.safeArea}>
      <StatusBar style="dark" />
      <ScrollView contentContainerStyle={styles.screen}>
        <View style={styles.header}>
          <View>
            <Text style={styles.eyebrow}>AIoT AGRI</Text>
            <Text style={styles.title}>Bảng điều khiển</Text>
            <Text style={styles.subtitle}>{deviceId}</Text>
          </View>
          <StatusPill status={status} />
        </View>

        <LinearGradient
          colors={["#f7fbf8", "#e4f2e7"]}
          start={{ x: 0, y: 0 }}
          end={{ x: 1, y: 1 }}
          style={styles.heroPanel}
        >
          <View style={styles.heroTopRow}>
            <View>
              <Text style={styles.heroLabel}>Tổng quan vườn</Text>
              <Text style={styles.heroValue}>
                {climate.stressLabel || connection.label || "Đang chờ dữ liệu"}
              </Text>
            </View>
            <Pressable style={styles.refreshButton} onPress={reload}>
              <Ionicons name="refresh" size={18} color={colors.greenDark} />
            </Pressable>
          </View>

          <Text style={styles.heroDescription}>
            {ai.message || "Dữ liệu realtime sẽ xuất hiện khi ESP gửi telemetry."}
          </Text>

          <View style={styles.heroChipRow}>
            <TinyChip icon="wifi-outline" label={connection.label || "Chưa rõ"} />
            <TinyChip
              icon="hardware-chip-outline"
              label={ai.label || "AI/Fallback"}
              tone={ai.route === "fallback" ? "warm" : "green"}
            />
            <TinyChip icon="toggle-outline" label={mode.label || "Tự động"} />
          </View>
        </LinearGradient>

        {status === "loading" && !state ? (
          <View style={styles.loadingPanel}>
            <ActivityIndicator color={colors.green} />
            <Text style={styles.loadingText}>Đang lấy dữ liệu ban đầu...</Text>
          </View>
        ) : null}

        {error ? (
          <View style={styles.errorPanel}>
            <Ionicons name="warning-outline" size={18} color={colors.danger} />
            <Text style={styles.errorText}>{error}</Text>
          </View>
        ) : null}

        <Section title="Khí hậu & cây trồng" icon="leaf-outline">
          <View style={styles.metricGrid}>
            <MetricCard
              label="Nhiệt độ"
              value={formatValue(climate.temperatureC, " °C")}
            />
            <MetricCard
              label="Độ ẩm"
              value={formatValue(climate.humidityPct, " %")}
              tone="cyan"
            />
            <MetricCard
              label="Ẩm đất"
              value={formatValue(climate.soilMoisturePct, " %")}
            />
            <MetricCard
              label="VPD"
              value={formatValue(climate.vpdKpa, " kPa")}
              tone="cyan"
            />
          </View>
          <Text style={styles.noteText}>
            Căng thẳng cây: {climate.stressLabel || "--"} · Xu hướng:{" "}
            {climate.trendLabel || "--"}
          </Text>
        </Section>

        <Section title="AI / Fallback" icon="hardware-chip-outline">
          <View style={styles.aiCard}>
            <Text style={styles.aiEngine}>{ai.engine || "Chưa xác định"}</Text>
            <Text style={styles.aiRoute}>
              Luồng xử lý: {ai.label || ai.route || "--"}
            </Text>
            <Text style={styles.aiMessage}>{ai.message || "--"}</Text>
            <View style={styles.confidenceBar}>
              <View
                style={[
                  styles.confidenceFill,
                  { width: `${Math.max(0, Math.min(ai.confidencePct || 0, 100))}%` },
                ]}
              />
            </View>
            <Text style={styles.noteText}>
              Độ tin cậy: {formatValue(ai.confidencePct, " %")}
            </Text>
          </View>
        </Section>

        <Section title="Thiết bị đang chạy" icon="construct-outline">
          <View style={styles.actuatorPanel}>
            <ActuatorRow
              label="Quạt"
              value={actuators.fanLabel || "--"}
              active={actuators.fanOn}
            />
            <ActuatorRow
              label="Bơm"
              value={actuators.pumpLabel || "--"}
              active={actuators.pumpOn}
            />
            <ActuatorRow
              label="Chế độ"
              value={mode.label || "--"}
              active={mode.value === "auto"}
            />
          </View>
          <Text style={styles.noteText}>
            {mode.description || "AI tự điều khiển khi ở chế độ tự động."}
          </Text>
        </Section>

        <Section title="Điều khiển thủ công" icon="options-outline">
          <Text style={styles.controlLabel}>Chế độ vận hành</Text>
          <View style={styles.modeGroup}>
            <ModeButton
              active={mode.value === "auto"}
              disabled={!state || isBusy}
              label="Tự động"
              onPress={() => changeMode("auto")}
            />
            <ModeButton
              active={mode.value === "manual"}
              disabled={!state || isBusy}
              label="Thủ công"
              onPress={() => changeMode("manual")}
            />
            <ModeButton
              active={mode.value === "paused"}
              disabled={!state || isBusy}
              label="Tạm dừng"
              onPress={() => changeMode("paused")}
            />
          </View>

          <View style={styles.manualPanel}>
            <View style={styles.manualHeader}>
              <View>
                <Text style={styles.controlLabel}>Quạt PWM</Text>
                <Text style={styles.controlValue}>{draftFanPwm} / 255</Text>
              </View>
              <View style={styles.stepper}>
                <FanStepButton
                  disabled={!canSendCommand}
                  icon="remove"
                  onPress={() => setDraftFanPwm((value) => clampFanPwm(value - 20))}
                />
                <FanStepButton
                  disabled={!canSendCommand}
                  icon="add"
                  onPress={() => setDraftFanPwm((value) => clampFanPwm(value + 20))}
                />
              </View>
            </View>

            <View style={styles.pwmTrack}>
              <View
                style={[
                  styles.pwmFill,
                  { width: `${Math.round((draftFanPwm / 255) * 100)}%` },
                ]}
              />
            </View>

            <View style={styles.pumpRow}>
              <View>
                <Text style={styles.controlLabel}>Bơm nước</Text>
                <Text style={styles.noteText}>
                  {draftPump ? "Sẽ bật bơm khi gửi lệnh." : "Sẽ tắt bơm khi gửi lệnh."}
                </Text>
              </View>
              <Switch
                disabled={!canSendCommand}
                onValueChange={setDraftPump}
                thumbColor={draftPump ? colors.green : "#d6dde0"}
                trackColor={{
                  false: "#d8e1db",
                  true: "#a8d9b8",
                }}
                value={draftPump}
              />
            </View>

            <Pressable
              disabled={!canSendCommand}
              onPress={submitManualCommand}
              style={[styles.sendButton, !canSendCommand && styles.buttonDisabled]}
            >
              {pendingAction === "command" ? (
                <ActivityIndicator color={colors.onPrimary} />
              ) : (
                <>
                  <Ionicons name="send" size={17} color={colors.onPrimary} />
                  <Text style={styles.sendButtonText}>Gửi lệnh thủ công</Text>
                </>
              )}
            </Pressable>
          </View>

          {isPaused ? (
            <Text style={styles.warningText}>
              Hệ thống đang tạm dừng an toàn. Chuyển sang thủ công trước khi gửi lệnh.
            </Text>
          ) : null}
          {actionMessage ? <Text style={styles.successText}>{actionMessage}</Text> : null}
          {actionError ? <Text style={styles.warningText}>{actionError}</Text> : null}
        </Section>

        <View style={styles.footerPanel}>
          <Text style={styles.footerText}>
            Sự kiện cuối: {lastEventType || "--"}
          </Text>
          <Text style={styles.footerText}>
            Cập nhật: {state?.updatedAt || "--"}
          </Text>
        </View>
      </ScrollView>
    </SafeAreaView>
  );
}

const styles = StyleSheet.create({
  safeArea: {
    flex: 1,
    backgroundColor: colors.background,
  },
  screen: {
    gap: 16,
    padding: 16,
    paddingBottom: 34,
  },
  header: {
    alignItems: "flex-start",
    flexDirection: "row",
    justifyContent: "space-between",
    gap: 12,
  },
  eyebrow: {
    color: colors.greenDark,
    fontSize: 12,
    fontWeight: "800",
    letterSpacing: 0,
    textTransform: "uppercase",
  },
  title: {
    color: colors.text,
    fontSize: 25,
    fontWeight: "800",
    letterSpacing: 0,
    marginTop: 5,
  },
  subtitle: {
    color: colors.muted,
    fontSize: 12,
    marginTop: 4,
  },
  statusPill: {
    alignItems: "center",
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderRadius: 999,
    borderWidth: 1,
    flexDirection: "row",
    gap: 7,
    paddingHorizontal: 10,
    paddingVertical: 7,
  },
  statusPillLive: {
    backgroundColor: colors.greenSoft,
    borderColor: colors.borderStrong,
  },
  statusDot: {
    backgroundColor: colors.yellow,
    borderRadius: 999,
    height: 8,
    width: 8,
  },
  statusDotLive: {
    backgroundColor: colors.green,
  },
  statusText: {
    color: colors.greenDark,
    fontSize: 12,
    fontWeight: "700",
  },
  tinyChip: {
    alignItems: "center",
    backgroundColor: "rgba(255, 255, 255, 0.72)",
    borderColor: colors.border,
    borderRadius: 999,
    borderWidth: 1,
    flexDirection: "row",
    gap: 6,
    paddingHorizontal: 10,
    paddingVertical: 7,
  },
  tinyChipWarm: {
    backgroundColor: "#fff7ed",
    borderColor: "#fed7aa",
  },
  tinyChipText: {
    color: colors.greenDark,
    fontSize: 12,
    fontWeight: "800",
  },
  tinyChipTextWarm: {
    color: colors.yellow,
  },
  heroPanel: {
    backgroundColor: colors.inkSoft,
    borderColor: colors.borderStrong,
    borderRadius: 10,
    borderWidth: 1,
    overflow: "hidden",
    padding: 18,
    shadowColor: "#1f2d22",
    shadowOffset: { height: 10, width: 0 },
    shadowOpacity: 0.1,
    shadowRadius: 20,
    elevation: 2,
  },
  heroTopRow: {
    alignItems: "center",
    flexDirection: "row",
    justifyContent: "space-between",
    gap: 12,
  },
  heroLabel: {
    color: colors.muted,
    fontSize: 13,
    fontWeight: "700",
  },
  heroValue: {
    color: colors.greenDark,
    fontSize: 24,
    fontWeight: "800",
    marginTop: 5,
  },
  heroDescription: {
    color: colors.text,
    fontSize: 14,
    lineHeight: 20,
    marginTop: 12,
  },
  heroChipRow: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 8,
    marginTop: 14,
  },
  refreshButton: {
    alignItems: "center",
    backgroundColor: colors.surface,
    borderColor: colors.borderStrong,
    borderRadius: 999,
    borderWidth: 1,
    height: 42,
    justifyContent: "center",
    width: 42,
  },
  loadingPanel: {
    alignItems: "center",
    backgroundColor: colors.panel,
    borderColor: colors.border,
    borderRadius: 8,
    borderWidth: 1,
    flexDirection: "row",
    gap: 10,
    padding: 14,
  },
  loadingText: {
    color: colors.text,
    fontWeight: "700",
  },
  errorPanel: {
    alignItems: "center",
    backgroundColor: "#fff1f2",
    borderColor: "#fecdd3",
    borderRadius: 8,
    borderWidth: 1,
    flexDirection: "row",
    gap: 10,
    padding: 14,
  },
  errorText: {
    color: colors.danger,
    flex: 1,
    fontWeight: "700",
  },
  section: {
    backgroundColor: colors.panel,
    borderColor: colors.border,
    borderRadius: 8,
    borderWidth: 1,
    padding: 15,
    shadowColor: "#1f2d22",
    shadowOffset: { height: 7, width: 0 },
    shadowOpacity: 0.05,
    shadowRadius: 14,
    elevation: 1,
  },
  sectionHeader: {
    alignItems: "center",
    flexDirection: "row",
    gap: 8,
    marginBottom: 12,
  },
  sectionTitle: {
    color: colors.text,
    fontSize: 16,
    fontWeight: "800",
  },
  metricGrid: {
    flexDirection: "row",
    flexWrap: "wrap",
    gap: 9,
  },
  metricCard: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderRadius: 10,
    borderWidth: 1,
    minHeight: 78,
    padding: 13,
    width: "48%",
  },
  metricLabel: {
    color: colors.muted,
    fontSize: 12,
    marginBottom: 8,
  },
  metricValue: {
    fontSize: 21,
    fontWeight: "800",
  },
  metricGreen: {
    color: colors.green,
  },
  metricCyan: {
    color: colors.cyan,
  },
  noteText: {
    color: colors.muted,
    fontSize: 13,
    lineHeight: 19,
    marginTop: 12,
  },
  aiCard: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderRadius: 10,
    borderWidth: 1,
    padding: 14,
  },
  aiEngine: {
    color: colors.greenDark,
    fontSize: 19,
    fontWeight: "800",
  },
  aiRoute: {
    color: colors.cyan,
    fontSize: 13,
    fontWeight: "800",
    marginTop: 6,
  },
  aiMessage: {
    color: colors.text,
    fontSize: 14,
    lineHeight: 20,
    marginTop: 10,
  },
  confidenceBar: {
    backgroundColor: "#d7e4da",
    borderRadius: 999,
    height: 8,
    marginTop: 14,
    overflow: "hidden",
  },
  confidenceFill: {
    backgroundColor: colors.green,
    height: "100%",
  },
  actuatorPanel: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderRadius: 10,
    borderWidth: 1,
    overflow: "hidden",
  },
  actuatorRow: {
    alignItems: "center",
    borderBottomColor: colors.border,
    borderBottomWidth: 1,
    flexDirection: "row",
    justifyContent: "space-between",
    paddingHorizontal: 14,
    paddingVertical: 14,
  },
  actuatorTitleWrap: {
    alignItems: "center",
    flexDirection: "row",
    gap: 9,
  },
  actuatorIndicator: {
    backgroundColor: "#cfd8d2",
    borderRadius: 999,
    height: 9,
    width: 9,
  },
  actuatorIndicatorActive: {
    backgroundColor: colors.green,
  },
  actuatorLabel: {
    color: colors.muted,
    fontSize: 14,
  },
  actuatorValue: {
    color: colors.text,
    fontSize: 14,
    fontWeight: "800",
  },
  actuatorValueActive: {
    color: colors.greenDark,
  },
  controlLabel: {
    color: colors.muted,
    fontSize: 13,
    fontWeight: "700",
  },
  controlValue: {
    color: colors.greenDark,
    fontSize: 24,
    fontWeight: "800",
    marginTop: 4,
  },
  modeGroup: {
    flexDirection: "row",
    gap: 8,
    marginBottom: 12,
  },
  modeButton: {
    alignItems: "center",
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderRadius: 8,
    borderWidth: 1,
    flex: 1,
    minHeight: 44,
    justifyContent: "center",
    paddingHorizontal: 8,
  },
  modeButtonActive: {
    backgroundColor: colors.greenSoft,
    borderColor: colors.borderStrong,
  },
  modeButtonText: {
    color: colors.muted,
    fontSize: 12,
    fontWeight: "800",
    textAlign: "center",
  },
  modeButtonTextActive: {
    color: colors.greenDark,
  },
  manualPanel: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderRadius: 10,
    borderWidth: 1,
    padding: 12,
  },
  manualHeader: {
    alignItems: "center",
    flexDirection: "row",
    justifyContent: "space-between",
    gap: 12,
  },
  stepper: {
    flexDirection: "row",
    gap: 8,
  },
  stepButton: {
    alignItems: "center",
    backgroundColor: colors.surface,
    borderColor: colors.borderStrong,
    borderRadius: 999,
    borderWidth: 1,
    height: 42,
    justifyContent: "center",
    width: 42,
  },
  pwmTrack: {
    backgroundColor: "#d7e4da",
    borderRadius: 999,
    height: 10,
    marginTop: 12,
    overflow: "hidden",
  },
  pwmFill: {
    backgroundColor: colors.green,
    height: "100%",
  },
  pumpRow: {
    alignItems: "center",
    borderTopColor: colors.border,
    borderTopWidth: 1,
    flexDirection: "row",
    justifyContent: "space-between",
    marginTop: 14,
    paddingTop: 14,
  },
  sendButton: {
    alignItems: "center",
    backgroundColor: colors.green,
    borderRadius: 10,
    flexDirection: "row",
    gap: 8,
    justifyContent: "center",
    marginTop: 14,
    minHeight: 46,
    paddingHorizontal: 14,
  },
  sendButtonText: {
    color: colors.onPrimary,
    fontSize: 14,
    fontWeight: "900",
  },
  buttonDisabled: {
    opacity: 0.45,
  },
  successText: {
    color: colors.greenDark,
    fontSize: 13,
    fontWeight: "800",
    lineHeight: 19,
    marginTop: 12,
  },
  warningText: {
    color: colors.yellow,
    fontSize: 13,
    fontWeight: "800",
    lineHeight: 19,
    marginTop: 12,
  },
  footerPanel: {
    backgroundColor: colors.surface,
    borderColor: colors.border,
    borderRadius: 10,
    borderWidth: 1,
    padding: 12,
  },
  footerText: {
    color: colors.muted,
    fontSize: 12,
    lineHeight: 18,
  },
});
