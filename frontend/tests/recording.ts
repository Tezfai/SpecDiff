/**
 * Films the steps in the browser and saves one video, with the name of each step below the page.
 * The browser itself makes the video, so no other program is needed.
 */

import { readFile, mkdtemp, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";

import type { Browser, Page } from "playwright-core";

const WIDTH = 1440;
const HEIGHT = 900;
const CAPTION = 60;
const LAST_PICTURE = 2500; // Milliseconds.
const ADDRESS = "http://recording.invalid/"; // Never asked: the files below are the answers.

type Scene = { at: number; text: string };

export class Recording {
  private frames: number[] = []; // When each picture was taken.
  private scenes: Scene[] = [];
  private writing: Promise<void>[] = [];
  private folder = "";
  private page: Page | undefined;

  async start(page: Page): Promise<void> {
    this.page = page;
    this.folder = await mkdtemp(join(tmpdir(), "specdiff-recording-"));
    await page.screencast.showActions({
      duration: 700,
      style: { title: "display: none", highlight: "outline: 3px solid #2563eb; border-radius: 6px" },
    });
    await page.screencast.start({
      size: { width: WIDTH, height: HEIGHT },
      quality: 90,
      onFrame: ({ data }) => {
        this.writing.push(writeFile(join(this.folder, `${this.frames.length}.jpg`), data));
        this.frames.push(Date.now());
      },
    });
  }

  scene(text: string): void {
    this.scenes.push({ at: Date.now(), text });
  }

  /** Play the pictures at their own speed on a canvas, and let the browser record that. */
  async save(browser: Browser, path: string): Promise<void> {
    const end = Date.now() + LAST_PICTURE;
    await this.page?.screencast.stop();
    await Promise.all(this.writing);
    const player = await browser.newPage();
    try {
      await player.route(`${ADDRESS}**`, async (route) => {
        const name = new URL(route.request().url()).pathname.slice(1);
        if (!name) return route.fulfill({ contentType: "text/html", body: "<!doctype html>" });
        return route.fulfill({ contentType: "image/jpeg", body: await readFile(join(this.folder, name)) });
      });
      await player.goto(ADDRESS);
      const saving = player.waitForEvent("download", { timeout: 0 });
      await player.evaluate(play, {
        frames: this.frames, scenes: this.scenes, end, width: WIDTH, height: HEIGHT, caption: CAPTION,
      });
      await (await saving).saveAs(path);
    } finally {
      await player.close();
      await rm(this.folder, { recursive: true, force: true });
    }
  }
}

type Film = { frames: number[]; scenes: Scene[]; end: number; width: number; height: number; caption: number };

/** Runs in the browser, so it can use nothing from this file. */
async function play({ frames, scenes, end, width, height, caption }: Film): Promise<void> {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height + caption;
  const draw = canvas.getContext("2d")!;
  const load = async (index: number) => createImageBitmap(await (await fetch(`/${index}.jpg`)).blob());
  const begin = frames[0] ?? end;
  const show = (picture: ImageBitmap, at: number) => {
    draw.drawImage(picture, 0, 0, width, height);
    draw.fillStyle = "#0f172a";
    draw.fillRect(0, height, width, caption);
    draw.fillStyle = "#ffffff";
    draw.font = "600 24px system-ui, sans-serif";
    draw.textBaseline = "middle";
    draw.fillText(scenes.findLast((scene) => scene.at <= at)?.text ?? "", 28, height + caption / 2);
  };
  show(await load(0), begin);

  const recorder = new MediaRecorder(canvas.captureStream(30), {
    mimeType: "video/mp4;codecs=avc1.640028",
    videoBitsPerSecond: 4_000_000,
  });
  const parts: Blob[] = [];
  recorder.ondataavailable = (event) => parts.push(event.data);
  const stopped = new Promise((resolve) => (recorder.onstop = resolve));
  recorder.start();
  const started = performance.now();
  for (const [index, at] of frames.entries()) {
    const late = performance.now() - started - (at - begin);
    if (late > 100 && index < frames.length - 1) continue; // Keep the speed rather than every picture.
    const picture = await load(index);
    await new Promise((resolve) => setTimeout(resolve, at - begin - (performance.now() - started)));
    show(picture, at);
    picture.close();
  }
  await new Promise((resolve) => setTimeout(resolve, end - begin - (performance.now() - started)));
  recorder.stop();
  await stopped;
  const link = document.createElement("a");
  link.href = URL.createObjectURL(new Blob(parts, { type: "video/mp4" }));
  link.download = "demo.mp4";
  link.click();
}
