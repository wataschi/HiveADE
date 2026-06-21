import { mount } from "svelte";
import "./app.css";
import App from "./App.svelte";

const nativeFetch = window.fetch.bind(window);
window.fetch = (input, init = {}) => {
  const url = typeof input === "string" ? input : input instanceof URL ? input.href : input.url;
  if (url.startsWith("/api")) {
    return nativeFetch(input, { ...init, credentials: "include" });
  }
  return nativeFetch(input, init);
};

mount(App, { target: document.getElementById("app") });
