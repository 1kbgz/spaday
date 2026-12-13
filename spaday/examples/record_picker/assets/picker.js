class RecordPicker extends HTMLElement {
  connectedCallback() {
    const button = document.createElement("button");
    button.textContent = this.getAttribute("label") ?? "Choose record";
    button.onclick = () =>
      this.dispatchEvent(
        new CustomEvent("record-selected", { detail: { id: this.getAttribute("record-id") } }),
      );
    this.replaceChildren(button);
  }
}
customElements.define("record-picker", RecordPicker);
