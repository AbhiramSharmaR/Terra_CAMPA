/** Deterministic, motion-free stand-in used when WebGL2 or animation is off. */
const DOTS: Array<[number, number, number]> = [
  [8, 22, 1.1],
  [17, 64, 0.9],
  [24, 38, 1.3],
  [33, 76, 1.0],
  [41, 18, 0.8],
  [48, 52, 1.2],
  [57, 30, 0.9],
  [63, 70, 1.1],
  [72, 44, 1.4],
  [81, 20, 0.8],
  [88, 61, 1.0],
  [93, 34, 0.9],
  [12, 44, 0.7],
  [29, 14, 1.0],
  [52, 84, 0.8],
  [68, 12, 0.9],
  [76, 82, 1.2],
  [91, 78, 0.8],
]

export function StaticParticles({ colors }: { colors: string[] }) {
  const palette = colors.length ? colors : ['#A9B59B']
  return (
    <svg
      className="fx-static"
      viewBox="0 0 100 100"
      preserveAspectRatio="none"
      role="img"
      aria-label="Static particle field"
    >
      {DOTS.map(([x, y, r], index) => (
        <circle
          key={`${x}-${y}`}
          cx={x}
          cy={y}
          r={r}
          fill={palette[index % palette.length]}
          opacity={0.5}
        />
      ))}
    </svg>
  )
}
