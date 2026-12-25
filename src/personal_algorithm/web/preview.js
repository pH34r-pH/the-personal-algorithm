const play = document.querySelector(".play");
if (play) play.onclick = () => {
  const frame = document.createElement("iframe");
  frame.src = play.dataset.player;
  frame.title = document.title;
  frame.allow = "autoplay; encrypted-media; picture-in-picture; fullscreen";
  play.parentNode.replaceChildren(frame);
};
document.querySelector("#copy").onclick = async () => {
  const url = location.origin + location.pathname;
  try {
    await navigator.clipboard.writeText(url);
    document.querySelector("#copy").textContent = "Copied";
  } catch {
    document.querySelector("#result").textContent = url;
  }
};
