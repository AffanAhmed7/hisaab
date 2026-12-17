// Seven-segment digits drawn in SVG, like an electronic energy meter's LCD.

const T = 6; // segment thickness
const W = 40;
const H = 70;

const hSeg = (x1: number, x2: number, yc: number) =>
  `${x1 + 2},${yc} ${x1 + T / 2 + 2},${yc - T / 2} ${x2 - T / 2 - 2},${yc - T / 2} ${x2 - 2},${yc} ${x2 - T / 2 - 2},${yc + T / 2} ${x1 + T / 2 + 2},${yc + T / 2}`;
const vSeg = (xc: number, y1: number, y2: number) =>
  `${xc},${y1 + 2} ${xc + T / 2},${y1 + T / 2 + 2} ${xc + T / 2},${y2 - T / 2 - 2} ${xc},${y2 - 2} ${xc - T / 2},${y2 - T / 2 - 2} ${xc - T / 2},${y1 + T / 2 + 2}`;

const SEGMENTS: Record<string, string> = {
  a: hSeg(T / 2, W - T / 2, T / 2),
  b: vSeg(W - T / 2, T / 2, H / 2),
  c: vSeg(W - T / 2, H / 2, H - T / 2),
  d: hSeg(T / 2, W - T / 2, H - T / 2),
  e: vSeg(T / 2, H / 2, H - T / 2),
  f: vSeg(T / 2, T / 2, H / 2),
  g: hSeg(T / 2, W - T / 2, H / 2),
};

const DIGITS: Record<string, string> = {
  "0": "abcdef",
  "1": "bc",
  "2": "abged",
  "3": "abgcd",
  "4": "fgbc",
  "5": "afgcd",
  "6": "afgedc",
  "7": "abc",
  "8": "abcdefg",
  "9": "abcdfg",
  "-": "g",
  " ": "",
};

type Props = {
  value: string;
  /** Pad to this many digits with unlit cells, like a real meter */
  cells?: number;
  className?: string;
  label?: string;
};

export function SevenSegment({ value, cells, className, label }: Props) {
  const chars = value.padStart(cells ?? value.length, " ").split("");
  const gap = 10;
  const width = chars.length * (W + gap) - gap + 8; // +8 for skew overhang
  return (
    <svg
      role="img"
      aria-label={label ?? value.trim()}
      viewBox={`0 0 ${width} ${H}`}
      className={className}
    >
      <g transform="skewX(-6) translate(6 0)">
        {chars.map((ch, i) => {
          const lit = DIGITS[ch] ?? "";
          return (
            <g key={i} transform={`translate(${i * (W + gap)} 0)`}>
              {Object.entries(SEGMENTS).map(([name, pts]) => (
                <polygon
                  key={name}
                  points={pts}
                  className={lit.includes(name) ? "fill-lcd-on" : "fill-lcd-off"}
                />
              ))}
            </g>
          );
        })}
      </g>
    </svg>
  );
}
