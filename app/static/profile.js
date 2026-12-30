// Profile picture and background: pick a file, crop and shrink it here, then upload it.
// Redrawing it also drops hidden photo details, such as where it was taken.
const editDialog = document.getElementById("edit-dialog");
document.getElementById("edit-profile").addEventListener("click", () => editDialog.showModal());

// A short message at the bottom. An open dialog covers the page, so then it goes inside the dialog.
function say(text, role) {
  document.querySelector(".toast")?.remove();
  const toast = document.createElement("p");
  toast.className = "toast";
  toast.role = role;
  toast.textContent = text;
  if (role === "status") toast.style.animation = "none"; // stays until the upload is done
  (document.querySelector("dialog[open]") ?? document.body).append(toast);
}

// Hidden series: a box with all of them, each with Unhide.
const hiddenDialog = document.getElementById("hidden-dialog");
document.getElementById("show-hidden").addEventListener("click", () => hiddenDialog.showModal());
hiddenDialog.querySelector(".add-head button").addEventListener("click", () => hiddenDialog.close());
hiddenDialog.querySelector(".titles").addEventListener("click", async (event) => {
  const button = event.target.closest("[data-unhide]");
  if (!button) return;
  button.disabled = true;
  try {
    await sendForm(button.dataset.unhide, { hide: "0" });
    const row = button.closest("li");
    const next = row.nextElementSibling ?? row.previousElementSibling;
    row.remove();
    (next?.querySelector("button") ?? hiddenDialog.querySelector(".add-head button")).focus();
    document.querySelector("[data-hidden-count]").textContent = hiddenDialog.querySelectorAll("li").length;
    hiddenDialog.querySelector(".empty").hidden = next !== null;
  } catch (error) {
    button.disabled = false;
    say(saveError(error), "alert");
  }
});

async function shrink(file, width, height) {
  const picture = await createImageBitmap(file); // fails if the browser can't read the file
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  const context = canvas.getContext("2d");
  context.fillStyle = "#FFFFFF"; // JPEG has no see-through parts, they would turn black
  context.fillRect(0, 0, width, height);
  // Fill the whole area and cut off what sticks out, equally on both sides.
  const scale = Math.max(width / picture.width, height / picture.height);
  const [w, h] = [picture.width * scale, picture.height * scale];
  context.drawImage(picture, (width - w) / 2, (height - h) / 2, w, h);
  return new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.85));
}

// The pictures themselves and the buttons in Edit profile all open the same file box.
for (const button of document.querySelectorAll("[data-picks]")) {
  button.addEventListener("click", () => document.querySelector(`[data-image="${button.dataset.picks}"] [type=file]`).click());
}

for (const form of document.querySelectorAll("[data-image]")) {
  const input = form.querySelector("[type=file]");
  input.addEventListener("change", async () => {
    const file = input.files[0];
    input.value = ""; // so picking the same file again works
    if (!file) return;
    input.disabled = true; // one upload at a time
    say("Saving…", "status");
    let problem = "Couldn’t open that file. Try a JPG or PNG picture.";
    try {
      const image = await shrink(file, Number(form.dataset.width), Number(form.dataset.height));
      problem = "Couldn’t save the picture. Check your connection and try again.";
      const body = new FormData();
      body.append("image", image, "image.jpg");
      const response = await fetch(form.action, { method: "POST", body });
      // A redirect means you were logged out, so nothing was saved.
      if (!response.ok || response.redirected) throw new Error(response.status);
      location.reload();
    } catch {
      say(problem, "alert");
      input.disabled = false;
    }
  });
}
