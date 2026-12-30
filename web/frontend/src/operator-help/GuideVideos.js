import { useRef, useState } from 'react';
import { vd2VideoChapters } from './vd2VideoChapters';
import fullDemo from '../assets/vd2-measurement-demo.webm';
import account from '../assets/experiment-help/account-practice.webm';
import acquisition from '../assets/experiment-help/recording-practice.webm';
import treatment from '../assets/experiment-help/treatment-practice.webm';

const videos = [
  { title: 'Sign in & change password', target: 'general-practice', src: account,
    chapters: [[0, 'First sign-in'], [3, 'Replace temporary password'], [6, 'Sign in again'],
      [9, 'Open account settings'], [12, 'Change password'], [21, 'Sign out']] },
  { title: 'Record a VD2 sample', target: 'vd2-practice', src: acquisition,
    chapters: [[0, 'Set up pairs'], [3, 'Record Bruit'], [6, 'Confirm position'], [9, 'Review result'], [12, 'Project Manifest']] },
  { title: 'Process & save data', target: 'treatment-lab', src: treatment,
    chapters: [[0, 'Choose data'], [3, 'Cleaning preview'], [6, 'Apply mask'], [9, 'Select reference'],
      [12, 'Calculate OD'], [15, 'Save result']] },
  { title: 'Full VD2 walkthrough', target: 'vd2-start', src: fullDemo, chapters: vd2VideoChapters },
];

export default function GuideVideos() {
  const [selected, setSelected] = useState(null);
  const [failed, setFailed] = useState(false);
  const player = useRef(null);
  const buttons = useRef([]);
  function choose(video) {
    setFailed(false);
    setSelected(video);
  }
  return <section className="guide-media" aria-label="Video and practice library">
    <h2>Watch or try a task</h2>
    <p>These examples use sample data. Practice stays on this page and sends no commands.</p>
    <div className="guide-media-grid">
      {videos.map((video, i) => <div key={video.target}>
        <strong>{video.title}</strong>
        <div>
          <button data-help="Watch or hide the demonstration for this task." type="button" ref={el => { buttons.current[i] = el; }}
            aria-label={'Watch ' + video.title} aria-expanded={selected === video}
            onClick={() => choose(selected === video ? null : video)}>
            <span aria-hidden="true">▶ </span>{selected === video ? 'Hide video' : 'Watch'}</button>
          <a data-help="Jump to the illustrated instructions for this demonstration." href={'#' + video.target} aria-label={'Go to ' + video.title}>
            {video.src === fullDemo ? 'Read steps' : 'Practice'} →</a>
        </div>
      </div>)}
    </div>
    {selected && <div className="guide-player" key={selected.target}>
      <header><h3>{selected.title}</h3>
        <button data-help="Close the player and return to the video list." type="button" onClick={() => {
          buttons.current[videos.indexOf(selected)].focus();
          choose(null);
        }}>Close video</button>
      </header>
      {failed ? <p role="alert">Video unavailable. <a data-help="Read the step-by-step instructions alongside the demonstration."
        href={'#' + selected.target}>Follow the illustrated steps instead.</a></p> : <>
        <video ref={player} src={selected.src} controls playsInline preload="metadata"
          aria-label={selected.title + ' video'} onError={() => setFailed(true)} />
        <nav aria-label="Jump to a video step">
          {selected.chapters.map(([time, title]) =>
            <button data-help="Jump to the selected step in the video." type="button" key={time} onClick={() => { player.current.currentTime = time; }}>
              <time>{Math.floor(time / 60)}:{String(time % 60).padStart(2, '0')}</time> {title}
            </button>)}
        </nav>
      </>}
    </div>}
  </section>;
}
