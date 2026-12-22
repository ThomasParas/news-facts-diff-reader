import "@testing-library/jest-dom/vitest";
import { cleanup } from "@testing-library/react";
import { afterEach } from "vitest";

afterEach(cleanup);

// jsdom does not implement scrolling. Current Chrome returns a promise here, so the stub does too.
window.scrollTo = (() => Promise.resolve()) as unknown as typeof window.scrollTo;
