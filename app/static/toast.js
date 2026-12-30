// A short message in the corner for 5 seconds. actions is a list of [button label, what it does].
function showToast(text, actions = []) {
  document.querySelector(".toast")?.remove();
  const toast = document.createElement("div");
  toast.className = "toast";
  toast.role = actions.length ? "status" : "alert";
  const message = document.createElement("span");
  message.textContent = text;
  toast.append(message);
  for (const [label, run] of actions) {
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = label;
    button.addEventListener("click", () => {
      toast.remove();
      run();
    });
    toast.append(button);
  }
  document.body.append(toast);
}

// Saves without leaving the page. values is a form, or an object with single values or lists.
async function sendForm(url, values) {
  const body = new URLSearchParams(values instanceof HTMLFormElement ? new FormData(values) : undefined);
  if (!(values instanceof HTMLFormElement)) {
    for (const [name, value] of Object.entries(values)) for (const one of [value].flat()) body.append(name, one);
  }
  body.set("stay", "1");
  const response = await fetch(url, { method: "POST", body });
  // A redirect means you were logged out, so nothing was saved.
  if (!response.ok || response.redirected) throw Object.assign(new Error("not saved"), { status: response.status });
  return response;
}

function saveError(error) {
  return error.status === 502
    ? "AniList isn’t answering right now, so nothing was saved. Try again in a minute."
    : "Couldn’t save that. Check your connection and try again.";
}
