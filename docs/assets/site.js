// Runs on every page view; "navigation.instant" swaps pages without a reload.
document$.subscribe(() => {
  const flash = (button, text) => {
    const label = button.dataset.label ?? (button.dataset.label = button.textContent);
    button.textContent = text;
    clearTimeout(button.timer);
    button.timer = setTimeout(() => (button.textContent = label), 1600);
  };
  const onCopy = (selector, read) =>
    document.querySelectorAll(selector).forEach((button) =>
      button.addEventListener("click", async () => {
        try {
          await navigator.clipboard.writeText(await read(button));
          flash(button, "Copied");
        } catch {
          flash(button, "Couldn't copy");
        }
      }),
    );
  onCopy("[data-copy]", (b) => b.dataset.copy);
  onCopy("[data-copy-from]", (b) => document.getElementById(b.dataset.copyFrom).textContent);
  onCopy("[data-copy-url]", async (b) => {
    const response = await fetch(b.dataset.copyUrl);
    if (!response.ok) throw new Error(response.statusText);
    return response.text();
  });

  const demo = document.querySelector("[data-demo]");
  if (!demo) return;
  const steps = [...demo.querySelectorAll("[data-step]")];
  const run = demo.querySelector("[data-run]");
  let timer;
  const show = (step) => {
    steps.forEach((s) => (s === step ? s.setAttribute("aria-current", "step") : s.removeAttribute("aria-current")));
    demo.querySelectorAll("[data-screen]").forEach((s) => (s.hidden = s.dataset.screen !== step.dataset.step));
  };
  const stop = () => {
    clearTimeout(timer);
    timer = undefined;
    run.textContent = "Run the test";
  };
  const play = (i) => {
    show(steps[i]);
    if (i + 1 === steps.length) return stop();
    timer = setTimeout(() => play(i + 1), 900);
  };
  steps.forEach((step, i) => {
    step.addEventListener("click", () => { stop(); show(step); });
    step.addEventListener("keydown", (event) => {
      const next = { ArrowDown: steps[i + 1], ArrowUp: steps[i - 1] }[event.key];
      if (!next) return;
      event.preventDefault();
      stop();
      next.focus();
      show(next);
    });
  });
  run.addEventListener("click", () => {
    if (timer) return stop();
    run.textContent = "Stop";
    play(0);
  });
});
