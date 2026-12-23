// Plain names for chart overlay labels and a simple rule against overlapping labels
// (client report issue 12: "swing_high", "ny_high" and "asian_low" showed raw and piled up).

const NAMES: Record<string, string> = {
  swing_high: "Swing high",
  swing_low: "Swing low",
  eqh: "Equal highs",
  eql: "Equal lows",
  pdh: "Prev. day high",
  pdl: "Prev. day low",
  pwh: "Prev. week high",
  pwl: "Prev. week low",
  asian_high: "Asian high",
  asian_low: "Asian low",
  london_high: "London high",
  london_low: "London low",
  ny_high: "New York high",
  ny_low: "New York low",
};

function plain(kind: string): string {
  const name = NAMES[kind];
  if (name) return name;
  const words = kind.replace(/_/g, " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

/** "Prev. day high", or "Prev. day high + 1" when two kinds share the price. */
export function liquidityLabel(kinds: readonly string[]): string {
  if (kinds.length === 0) return "";
  return kinds.length === 1 ? plain(kinds[0]) : `${plain(kinds[0])} + ${kinds.length - 1}`;
}

export type LabelBox = { x: number; y: number; width: number };

const LINE_HEIGHT = 12;

/** For each label in order: draw it (true) unless it would overlap one already drawn. */
export function placeLabels(labels: readonly LabelBox[]): boolean[] {
  const placed: LabelBox[] = [];
  return labels.map((l) => {
    const clash = placed.some(
      (p) =>
        Math.abs(p.y - l.y) < LINE_HEIGHT && l.x < p.x + p.width + 4 && p.x < l.x + l.width + 4,
    );
    if (clash) return false;
    placed.push(l);
    return true;
  });
}
