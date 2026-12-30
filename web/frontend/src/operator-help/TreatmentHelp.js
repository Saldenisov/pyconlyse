import React from 'react';
import { GuideEntry } from './lab/Practice';
import TreatmentPractice from './lab/TreatmentPractice';

export default function TreatmentHelp() {
  return <section id="help-treatment" aria-labelledby="help-treatment-title">
    <h2 id="help-treatment-title">Data Treatment</h2>
    <p>Use a project manifest to process saved samples together. Use a folder to inspect individual maps,
      adjust cleaning and choose a DAT file name. The exercise uses synthetic data and starts with a folder.</p>
    <TreatmentPractice />
    <div id="treatment-load">
      <h3>1 · Load a project or sample</h3>
      <GuideEntry title="Check a fluorescence DAT or H5 before analysis">
        <p>In the VD2 recording result choose <strong>Open fluorescence DAT in Data Treatment</strong>.
          Alternatively, select the saved file in the project tree. Check the sample name and the
          <strong> Fluorescence · mean − Bruit (counts)</strong> label on the fluorescence preview.</p>
        <p>The corrected signal already includes background subtraction. Inspect the corresponding H5 to
          check the acquisition details. For an unexpected baseline, compare the gain and sweep with
          the referenced <a data-help="Check how to record or reuse a fluorescence background."
            href="#vd2-fluorescence">Bruit recording</a> before interpreting the map.</p>
      </GuideEntry>
      <GuideEntry title="Open a VD2 manifest and select samples" open>
        <ol>
          <li>In VD2, check <strong>History &amp; files → Previous measurements</strong> when the history is collapsed.
            Choose <strong>View in Data Treatment</strong> on the sample or <strong>Project manifest</strong> in the recording result.</li>
          <li>Already in <strong>Data Treatment</strong>? Select <strong>VD2</strong>. Right-click the project folder or
            manifest JSON and choose <strong>Calculate according to manifest…</strong>. Where the path field appears,
            browse using <strong>…</strong> or enter the server path and click <strong>Load manifest</strong>.</li>
          <li>Check the project, sample names and any background reused from another sample. Select only ready entries.
            A disabled sample has a reason next to its name.</li>
        </ol>
      </GuideEntry>
      <GuideEntry title="Use a folder or assign old files by hand" open>
        <p>Click <strong>Select Folder</strong>, then a folder name in the tree. Right-click a standard sample
          folder and choose <strong>Set</strong>. For older separate files, choose <strong>ABS+BASE+NOISE</strong>
          and right-click each file to assign its role.</p>
        <dl className="experiment-help-options">
          <dt>Set ABS</dt><dd>Absorption exposure with the signal of interest.</dd>
          <dt>Set BASE</dt><dd>Illuminated reference without the excitation.</dd>
          <dt>Set NOISE</dt><dd>Compatible dark background, also called Bruit.</dd>
        </dl>
        <p>Check <strong>Preview</strong> before calculating. For an interleaved VD2 run use the paired data entry.
          Use <strong>V0 legacy</strong> only for the corresponding V0 files.</p>
        <figure className="experiment-help-figure">
          <div className="oh-lab-diagram" role="img"
            aria-label="VD2 workspace diagram with the folder tree beside the ABS map and the toolbar below the map">
            <div><strong>1 · Select Folder</strong>
              <span>▾ Water</span><span>　ABS.h5</span><span>　BASE.h5</span><span>　Bruit.h5</span>
            </div>
            <div><strong>2 · Preview</strong><div className="oh-lab-bands"><span>Pre-pulse</span></div></div>
            <div><strong>3 · Calculation mode</strong><span>Calculate OD</span><span>Cleaning</span></div>
          </div>
          <figcaption>Workspace diagram with example data. Select inputs on the left and inspect the map
            before using the toolbar below Preview.</figcaption>
        </figure>
      </GuideEntry>
    </div>
    <div id="treatment-clean">
      <h3>2 · Review cleaning</h3>
      <GuideEntry title="Inspect a SAM preview before applying the selection" open>
        <ol>
          <li>Open <strong>Cleaning</strong>. Select <strong>Absorption</strong>, <strong>Base</strong> or <strong>Bruit / Noise</strong>.</li>
          <li>Open <strong>Cleaning settings</strong>. SAM angle compares spectral shape. Surface deviation limits changes
            in integrated intensity. Click <strong>Preview cleaning</strong> and inspect the curves and number kept.</li>
          <li>Use <strong>Apply mask to H5</strong> to save this selection, or <strong>Reset preview</strong> to discard
            the proposal. Repeat for the other inputs as needed. Changing thresholds requires a fresh preview.</li>
        </ol>
        <p>In the manifest dialog, <strong>SAM cleaning for separate ABS/BASE</strong> applies to separate exposures.
          The option is unavailable for a selection containing only paired runs.</p>
      </GuideEntry>
    </div>
    <div id="treatment-calculate">
      <h3>3 · Calculate optical density</h3>
      <GuideEntry id="treatment-reference" title="Choose the OD calculation and mark the pre-pulse reference" open>
        <dl className="experiment-help-options">
          <dt>Matched BASE + spectral correction · OD of sums</dt><dd>Match the BASE brightness, correct the spectrum
            and combine intensities before taking the logarithm.</dd>
          <dt>Matched BASE + spectral correction · Mean individual OD</dt><dd>Calculate OD for each corrected match,
            then average the OD values.</dd>
          <dt>Classic · OD of averages</dt><dd>Use the ratio of average intensities without spectral matching.</dd>
        </dl>
        <p>For matched modes, inspect the ABS map. Drag along the time axis to mark a region before signal onset.
          In a manifest, use <strong>Draw ABS window</strong> or <strong>Edit ABS window</strong> for each selected sample.
          Inspect each recorded reference rather than copying the example row numbers.</p>
        <p>With a paired file, check <strong>First frame with electrons</strong> against the trigger order when offered.
          Native paired recordings can carry their own phase. With individual inputs click <strong>Calculate OD</strong>
          and inspect the map, kinetics and spectra.</p>
      </GuideEntry>
    </div>
    <div id="treatment-save">
      <h3>4 · Save and verify</h3>
      <GuideEntry title="Save one DAT result or run the project queue" open>
        <ul>
          <li><strong>Single result.</strong> When the result is ready, check <strong>Save Folder</strong> and
            <strong> Save File Name</strong>. Click <strong>Save Result</strong>. Verify the reported output path.
            Right-click the DAT file and choose <strong>Open in Preview</strong> to check it.</li>
          <li><strong>Manifest.</strong> Use <strong>Calculate new only</strong> for missing results.
            <strong> Recalculate all</strong> also processes selected samples with existing results.
            Wait for each job to complete and check its saved path.</li>
          <li><strong>Several folders.</strong> Tick sample folders and right-click the selection.
            Choose <strong>Clean, calculate &amp; save</strong> for a new cleaning pass.
            <strong> Calculate &amp; save</strong> skips that pass. Expand <strong>Queue</strong> and review each job.</li>
        </ul>
      </GuideEntry>
    </div>
    <div id="treatment-problems">
      <h3>Data Treatment troubleshooting</h3>
      <GuideEntry id="treatment-access" title="The server rejected the request (HTTP 401)">
        <p>Keep this page open. Check the Web address and ask the operator to verify the server access mode.
          If a calculation was in progress, check the job list before submitting it again.</p>
      </GuideEntry>
      <GuideEntry id="treatment-path" title="The path is outside the allowed treatment roots">
        <p>Use the server folder tree or the manifest browser. A path on a remote browser’s own computer may not exist
          on Everest. Verify the VD2 profile and the project root. If access is still denied, ask the operator
          to check the configured roots for the project.</p>
      </GuideEntry>
      <GuideEntry id="treatment-input" title="A sample is disabled or a manifest input changed">
        <p>Return to Previous measurements. Wait for conversion and verification. Check the sample’s ABS/BASE and
          compatible Bruit. Refresh the tree and reopen the manifest. If an input was replaced, recheck the sample
          and reference before resubmitting. Keep the original data when verification fails.</p>
      </GuideEntry>
      <GuideEntry id="treatment-cleaning" title="Calculate OD is disabled or the cleaning preview is stale">
        <p>Check the assigned inputs and the queue. Apply or reset any pending cleaning preview.
          After changing thresholds, preview again. For a matched mode, mark the pre-pulse window on the ABS image.</p>
      </GuideEntry>
      <GuideEntry id="treatment-signal" title="OD has the wrong sign, gaps or unexpected noise">
        <p>Check ABS and BASE assignments, the paired trigger phase, the dark background and the reference interval.
          Inspect the raw signal for saturation or near-zero intensities. A missing value does not mean zero absorption.
          Compare retained map counts and keep the original result under a different name when testing changes.</p>
      </GuideEntry>
      <GuideEntry id="treatment-output" title="The DAT file is missing after calculation">
        <p>For a single calculation, click Save Result and verify the destination. For a queued job, expand Queue
          and check the sample status and output path. A skipped existing result may already be on disk.
          Refresh the tree before repeating a job.</p>
      </GuideEntry>
    </div>
  </section>;
}
