// Alert wording shared by the alerts pages (task 3.7; Detailed Design 5.2 Alerts).

import type { AlertRule, AlertTemplate } from "@/lib/types";

export const TEMPLATES: { value: AlertTemplate; option: string; zone: boolean }[] = [
  { value: "setup_confirmed", option: "A setup is confirmed", zone: false },
  { value: "enter_ob", option: "Price enters an order block", zone: true },
  { value: "enter_fvg", option: "Price enters a fair value gap", zone: true },
  { value: "mitigation_50", option: "A zone is 50% mitigated", zone: true },
  { value: "setup_invalidated", option: "A setup is invalidated", zone: false },
  { value: "score_threshold", option: "A setup's score crosses the minimum", zone: false },
];

const NAMES: Record<AlertTemplate, string> = {
  setup_confirmed: "Setup confirmed",
  enter_ob: "Price enters an OB",
  enter_fvg: "Price enters an FVG",
  mitigation_50: "50% mitigation",
  setup_invalidated: "Setup invalidated",
  score_threshold: "Score crosses",
};

export function templateName(template: AlertTemplate, minScore?: number): string {
  return template === "score_threshold" && minScore !== undefined
    ? `Score crosses ${minScore}`
    : NAMES[template];
}

export function isZoneTemplate(template: AlertTemplate): boolean {
  return TEMPLATES.some((t) => t.value === template && t.zone);
}

export const TF_OPTIONS = [
  { value: "15m", label: "15m Scalping" },
  { value: "1h", label: "1H Intraday" },
  { value: "4h", label: "4H Swing" },
] as const;

export function directionLabel(direction: string | null): string {
  if (direction === "bull") return "Bullish";
  if (direction === "bear") return "Bearish";
  return "Both directions";
}

const REASONS: Record<string, string> = {
  plan_assets: "Inactive: commodities need Pro",
  plan_custom: "Inactive: custom settings need Pro",
  plan_limit: "Inactive: over your plan's alert limit",
};

export type RuleStatus = { text: string; tone: "ok" | "warn" | "muted" | "pro"; upgrade: boolean };

/** What the Status column says (design board "Main"). */
export function ruleStatus(
  rule: AlertRule,
  names: Record<string, string>,
  isPro: boolean,
): RuleStatus {
  if (rule.inactive_reason) {
    const text = REASONS[rule.inactive_reason] ?? "Inactive";
    return { text, tone: "pro", upgrade: !isPro };
  }
  if (rule.paused) return { text: "Paused", tone: "muted", upgrade: false };
  if (rule.suspended_instruments.length > 0) {
    const list = rule.suspended_instruments.map((c) => names[c] ?? c).join(", ");
    return { text: `Data delayed: alerts paused for ${list}`, tone: "warn", upgrade: false };
  }
  return { text: "Active", tone: "ok", upgrade: false };
}

export const HISTORY_STATUS: Record<string, { text: string; tone: string }> = {
  sent: { text: "Sent", tone: "ok" },
  queued: { text: "Sending", tone: "muted" },
  suppressed: { text: "Not sent", tone: "muted" },
  failed: { text: "Failed", tone: "bad" },
};
