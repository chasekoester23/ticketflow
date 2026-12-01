"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState } from "react";

/**
 * The product film. Nothing is downloaded until someone presses play: the poster is a still,
 * and the video element has no source until then. Phones get the 4:5 cut with its large captions;
 * everything wider gets the widescreen film. Sound plays only because the visitor asked for it.
 */
const PLAY_EVENT = "qs:film-play";
const PHONE = "(max-width: 720px)";
const SOURCES = { wide: "/site/quarvera-film-1080p.mp4", tall: "/site/quarvera-film-4x5.mp4" };

// Scene starts in the finished film (both cuts share one timeline).
const CHAPTERS = [
  { at: 5.6, label: "Ticket to verified record" },
  { at: 25.7, label: "Delivery records" },
  { at: 33.3, label: "Trucking" },
  { at: 40.0, label: "Invoice checks" },
  { at: 47.3, label: "Project costs" },
];
const stamp = (s: number) => `${Math.floor(s / 60)}:${String(Math.round(s % 60)).padStart(2, "0")}`;

function PlayIcon({ size = 22 }: { size?: number }) {
  return <svg aria-hidden="true" viewBox="0 0 24 24" width={size} height={size}><path d="M8 5.5v13l11-6.5z" fill="currentColor" /></svg>;
}

/** Hero link to the film: scrolls to it and starts it, inside the same click so sound is allowed. */
export function WatchFilmButton({ className = "" }: { className?: string }) {
  return <a href="#film" className={className} onClick={(e) => {
    e.preventDefault();
    (document.querySelector(".qs-film-screen") ?? document.getElementById("film"))?.scrollIntoView({ behavior: "smooth", block: "center" });
    window.dispatchEvent(new Event(PLAY_EVENT));
  }}>
    <PlayIcon size={18} />Watch the 1-minute film
  </a>;
}

export function FilmPlayer() {
  const video = useRef<HTMLVideoElement>(null);
  const [started, setStarted] = useState(false);
  const [ended, setEnded] = useState(false);
  const [chapter, setChapter] = useState(-1);

  const play = useCallback((at?: number) => {
    const v = video.current;
    if (!v) return;
    if (!v.getAttribute("src")) v.src = window.matchMedia(PHONE).matches ? SOURCES.tall : SOURCES.wide;
    if (at !== undefined) {
      if (v.readyState >= 1) v.currentTime = at;
      else v.addEventListener("loadedmetadata", () => { v.currentTime = at; }, { once: true });
    }
    setStarted(true);
    setEnded(false);
    v.play().catch(() => { /* the visitor can press play on the controls */ });
  }, []);

  useEffect(() => {
    const onPlay = () => play();
    window.addEventListener(PLAY_EVENT, onPlay);
    return () => window.removeEventListener(PLAY_EVENT, onPlay);
  }, [play]);

  return <div className="qs-film-player">
    <div className={`qs-film-screen${started ? " is-started" : ""}`}>
      <video ref={video} preload="none" playsInline controls={started} controlsList="nodownload"
        aria-label="Quarvera product film, about one minute. Captions are part of the picture."
        onEnded={() => setEnded(true)}
        onPlay={() => setEnded(false)}
        onTimeUpdate={(e) => {
          const t = e.currentTarget.currentTime;
          setChapter(CHAPTERS.reduce((found, c, i) => (t >= c.at - 0.2 ? i : found), -1));
        }} />

      {!started && <button type="button" className="qs-film-poster" onClick={() => play()} aria-label="Play the Quarvera film, 1 minute">
        <picture>
          <source media={PHONE} srcSet="/site/film-poster-4x5.webp" width={864} height={1080} />
          <img src="/site/film-poster-16x9.webp" width={1600} height={900} alt="" loading="lazy" decoding="async" />
        </picture>
        <span className="qs-film-play"><span className="qs-film-play-disc"><PlayIcon size={30} /></span><span className="qs-film-play-text">Watch the film<small>1:01 · sound optional</small></span></span>
      </button>}

      {ended && <div className="qs-film-end" role="group" aria-label="After the film">
        <p className="qs-film-end-title">See it with your own tickets.</p>
        <p className="qs-film-end-text">A 30-minute walkthrough built around how your company buys material and pays for trucking.</p>
        <div className="qs-film-end-actions">
          <Link href="/demo" className="qs-btn qs-btn-primary qs-btn-lg">Request a demo</Link>
          <button type="button" className="qs-film-replay" onClick={() => play(0)}>Watch again</button>
        </div>
      </div>}
    </div>

    <ol className="qs-film-chapters" aria-label="Jump to a part of the film">
      {CHAPTERS.map((c, i) => <li key={c.label}>
        <button type="button" aria-current={i === chapter ? "step" : undefined} onClick={() => play(c.at)}>
          <span>{stamp(c.at)}</span>{c.label}
        </button>
      </li>)}
    </ol>
  </div>;
}
