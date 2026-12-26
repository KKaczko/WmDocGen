import { useState } from "react";
import { Link } from "react-router";

import type { FlowRef, FlowStep, FlowView, Manifest, Segment } from "../contract";
import { useExplorer } from "../data/explorer-context";
import { useResource } from "../data/use-resource";
import { servicePath } from "./labels";
import { RichText } from "./RichText";
import { SectionHeading } from "./SectionHeading";

type ConditionValues = Manifest["disclosure"]["conditionValues"];

/**
 * How a FLOW service runs, step by step: calls, conditions, loops and what happens after a
 * failure. Python prepared every text; this only shows them. The file is loaded when the
 * reader opens the section.
 */
export function ConditionalFlowSection({
  serviceId,
  flow,
}: {
  serviceId: string;
  flow: FlowRef | null;
}) {
  const [open, setOpen] = useState(false);
  if (flow === null) return null;
  return (
    <section className="section" aria-labelledby="flow-title">
      <SectionHeading id="flow-title" source="analysis">
        How it runs
      </SectionHeading>
      <details
        className="flow"
        onToggle={(event) => {
          setOpen(event.currentTarget.open);
        }}
      >
        <summary>
          Show the steps in order ({plural(flow.decisions, "decision")},{" "}
          {plural(flow.calls, "call")})
        </summary>
        {open ? <FlowLoader serviceId={serviceId} /> : null}
      </details>
    </section>
  );
}

function FlowLoader({ serviceId }: { serviceId: string }) {
  const { repository, manifest } = useExplorer();
  const resource = useResource(() => repository.flow(serviceId), serviceId);
  if (resource.status === "loading") {
    return (
      <p className="status-line" role="status">
        Loading the steps…
      </p>
    );
  }
  if (resource.status === "error") {
    return (
      <p className="status-line error" role="alert">
        {resource.error.message}
      </p>
    );
  }
  return <FlowContent flow={resource.data} conditionValues={manifest.disclosure.conditionValues} />;
}

export function FlowContent({
  flow,
  conditionValues,
}: {
  flow: FlowView;
  conditionValues: ConditionValues;
}) {
  return (
    <div className="flow-content">
      <p className="note">{flow.intro}</p>
      {conditionValues === "excluded" ? (
        <p className="note">Condition values (case labels) are not included in this export.</p>
      ) : null}
      {flow.steps.length > 0 ? (
        <ol className="flow-steps">
          {flow.steps.map((step, index) => (
            <Step key={String(index)} step={step} />
          ))}
        </ol>
      ) : null}
      <More count={flow.stepsHidden} noun="step" />
      {flow.sources.length > 0 ? (
        <>
          <p>{flow.sourcesIntro}</p>
          <ul className="flow-sources">
            {flow.sources.map((source) => (
              <li key={source.path}>
                <code>{source.path}</code>: <RichText segments={source.text} />
              </li>
            ))}
          </ul>
          <More count={flow.sourcesHidden} noun="field" />
        </>
      ) : null}
      {flow.limits.map((limit, index) => (
        <p key={String(index)} className="note">
          Limit of the analysis: <RichText segments={limit} />.
        </p>
      ))}
    </div>
  );
}

/** One step; a step with steps inside can be folded. */
function Step({ step }: { step: FlowStep }) {
  if (step.children.length === 0) {
    return (
      <li className={`flow-step-${step.kind}`}>
        <StepText step={step} links />
      </li>
    );
  }
  return (
    <li className={`flow-step-${step.kind}`}>
      <details open>
        {/* A summary is itself the control, so it holds no links (see the line below it). */}
        <summary>
          <StepText step={step} links={false} />:
        </summary>
        {step.targetId !== null && codeOf(step.text) !== "" ? (
          <p className="flow-open">
            <ServiceLink name={codeOf(step.text)} />
          </p>
        ) : null}
        <ul className="flow-steps">
          {step.children.map((child, index) => (
            <Step key={String(index)} step={child} />
          ))}
        </ul>
      </details>
    </li>
  );
}

function StepText({ step, links }: { step: FlowStep; links: boolean }) {
  return (
    <>
      <RichText segments={links ? step.text : unlinked(step.text)} />
      {step.never ? <span className="chip flow-never">never runs</span> : null}
    </>
  );
}

function More({ count, noun }: { count: number; noun: string }) {
  if (count <= 0) return null;
  return <p className="note">And {plural(count, `more ${noun}`)} not shown.</p>;
}

function ServiceLink({ name }: { name: string }) {
  return (
    <Link to={servicePath(name)} className="code-link">
      <code>{name}</code>
    </Link>
  );
}

function plural(count: number, noun: string): string {
  return `${String(count)} ${noun}${count === 1 ? "" : "s"}`;
}

function unlinked(segments: readonly Segment[]): Segment[] {
  return segments.map((segment) => (segment.kind === "code" ? { ...segment, ref: null } : segment));
}

function codeOf(segments: readonly Segment[]): string {
  const code = segments.find((segment) => segment.kind === "code");
  return code?.kind === "code" ? code.code : "";
}
