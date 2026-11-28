const galleryImage = document.getElementById("gallery-image");
const thumbnails = document.querySelectorAll("[data-gallery-photo]");
for (const link of thumbnails) {
    link.addEventListener("click", (event) => {
        if (event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        galleryImage.src = link.href;
        galleryImage.alt = link.querySelector("img").alt;
        for (const item of thumbnails) item.removeAttribute("aria-current");
        link.setAttribute("aria-current", "true");
    });
}

document.body.addEventListener("htmx:afterRequest", (event) => {
    if (event.detail.elt.id === "fitting") {
        document.getElementById("fitting-network-error").hidden = !event.detail.failed;
    }
});
