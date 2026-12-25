import type { ComputerStep, ComputerTask } from "@/lib/api";

export const STATE_LABEL: Record<ComputerTask["state"], string> = {
  ready: "Waiting for the PC",
  executing: "Working",
  verifying: "Checking the result",
  paused: "Paused",
  awaiting_approval: "Needs your yes",
  awaiting_information: "Has a question",
  completed: "Done",
  failed: "Not done",
  cancelled: "Cancelled",
};

export const FINISHED: ComputerTask["state"][] = ["completed", "failed", "cancelled"];

/** A step in plain words. `target` is the control's name, when it is known. */
export function describeStep(step: Partial<ComputerStep>, target = ""): string {
  const text = String(step.text ?? "");
  const on = target || String(step.ref ?? "a control");
  switch (step.action) {
    case "open_app":
      return `Open ${step.app}`;
    case "focus_app":
      return `Switch to ${step.app}`;
    case "click":
      return `Press "${on}"`;
    case "set_text":
      return `Write "${text.length > 80 ? `${text.slice(0, 80)}…` : text}"`;
    case "press_key":
      return `Press the ${step.key} key${target ? ` in ${target}` : ""}`;
    case "scroll":
      return `Scroll ${step.direction}`;
    case "wait":
      return "Wait";
    case "ask":
      return `Ask: ${step.question}`;
    case "done":
      return "Finish";
    default:
      return "An answer ARIA could not use";
  }
}
