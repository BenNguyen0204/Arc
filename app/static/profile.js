// Profile picture and background: pick a file, crop and shrink it here, then upload it.
// Redrawing it also drops hidden photo details, such as where it was taken.
const imageError = document.getElementById("image-error");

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

for (const button of document.querySelectorAll("[data-choose]")) {
  const { form } = button;
  const input = form.querySelector("[type=file]");
  button.addEventListener("click", () => input.click());
  input.addEventListener("change", async () => {
    const file = input.files[0];
    input.value = ""; // so picking the same file again works
    if (!file) return;
    const label = button.textContent;
    imageError.textContent = "";
    button.disabled = true;
    button.textContent = "Saving…";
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
      imageError.textContent = problem;
      button.disabled = false;
      button.textContent = label;
    }
  });
}
