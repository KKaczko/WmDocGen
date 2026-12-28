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
      {description?.sections.map((section) =>
        section.key === "detailedFlow" ? (
          // The chapters of a long text: "What happens" above says each in one line.
          <details key={section.key} className="description-part">
            <summary>
              {`${TITLES[section.key]}, in ${String(section.parts.length)} ${
                section.parts.length === 1 ? "part" : "parts"
              }`}
            </summary>
            <Blocks section={section} />
          </details>
        ) : (
          <div key={section.key} className="description-part">
            <h3>{TITLES[section.key]}</h3>
            <Blocks section={section} />
          </div>
        ),
      )}
      {description !== null ? (
        <p className="muted small">
          Written by <code>{description.model}</code>.
        </p>
      ) : null}
    </section>
  );
}
