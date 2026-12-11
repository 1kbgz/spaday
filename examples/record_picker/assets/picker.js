class RecordPicker extends HTMLElement {
  connectedCallback() {
    const button = document.createElement("button");
    button.textContent = "Choose Operations";
    button.onclick = () =>
      this.dispatchEvent(new CustomEvent("record-selected", { detail: { id: "ops" } }));
    this.replaceChildren(button);
  }
}
customElements.define("record-picker", RecordPicker);
