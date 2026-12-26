import type { Description } from "../contract";
import { Blocks, TITLES, UnverifiedNotes, WARNINGS } from "./DescriptionSection";
import { SectionHeading } from "./SectionHeading";

/** An overview or entry-point file, with its review state, or a note that there is none. */
export function OverviewSection({
  description,
  id,
  missing,
  title = "Overview",
}: {
  description: Description | null;
  id: string;
  missing: string;
  title?: string;
}) {
  const warning = description === null ? undefined : WARNINGS[description.state];
  return (
    <section className="section description" aria-labelledby={id}>
      <SectionHeading id={id} source={description?.state ?? "none"}>
        {title}
      </SectionHeading>
      {description === null ? <p className="muted">{missing}</p> : null}
      {warning !== undefined ? (
        <p className="warning" role="note">
          {warning}
        </p>
      ) : null}
      {description !== null ? <UnverifiedNotes description={description} /> : null}
      {description?.sections.map((section) => (
        <div key={section.key} className="description-part">
          <h3>{TITLES[section.key]}</h3>
          <Blocks section={section} />
        </div>
      ))}
      {description !== null ? (
        <p className="muted small">
          Written by <code>{description.model}</code>.
        </p>
      ) : null}
    </section>
  );
}
