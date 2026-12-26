import { CHANGED_GROUPS, describe, type Group, GROUPS } from "@/lib/outcomes";

/**
 * How many passages changed, and how. `most` is the longest bar next to this one, so that bars can be
 * compared. Unchanged passages are left out. The numbers must stand next to the bar as text.
 */
export function ChangesBar(props: { groups: Record<Group, number>; most: number }) {
  const shown = CHANGED_GROUPS.filter((group) => props.groups[group] > 0);
  const total = shown.reduce((sum, group) => sum + props.groups[group], 0);
  if (total === 0) return null;
  return (
    <span className="changes-bar" role="img" aria-label={describe(props.groups)}>
      <span style={{ width: `${(100 * total) / Math.max(props.most, total)}%` }}>
        {shown.map((group) => (
          <span
            key={group}
            className={`fill ${group}`}
            style={{ flexGrow: props.groups[group] }}
            title={`${GROUPS[group].label}: ${props.groups[group]}`}
          />
        ))}
      </span>
    </span>
  );
}
