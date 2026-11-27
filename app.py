from pathlib import Path
import json
import uuid
import streamlit as st
import engine

st.set_page_config(page_title='Shortlist · Local Shorts Studio', page_icon='✦', layout='wide')
st.markdown('''<style>
.stApp {background:#0c1018;color:#e8edf5}
h1 {letter-spacing:-2px!important;font-size:3.4rem!important}
[data-testid="stSidebar"] {background:#141b28}
[data-testid="stMetric"] {background:#151f30;border:1px solid #29384e;border-radius:14px;padding:16px}
.stButton>button[kind="primary"] {background:#b5ff69;color:#15220a;border:0}
.eyebrow {font-size:12px;letter-spacing:3px;color:#b5ff69;font-weight:700}
.sub {color:#94a4bb;font-size:18px;max-width:760px}
</style>''', unsafe_allow_html=True)

with st.sidebar:
    st.markdown('### ✦ SHORTLIST')
    st.caption('YOUR LOCAL SHORTS STUDIO')
    st.divider()
    transcription = st.selectbox('Speech processing', ['Local', 'Groq'])
    writing = st.selectbox('Titles & publishing metadata', ['Local draft', 'Groq', 'Ollama'])
    key = ''
    if transcription == 'Groq' or writing == 'Groq':
        st.caption('Groq has a rate-limited free plan. Audio/transcripts are sent to Groq only when you choose it. Use a free-plan account to avoid paid usage.')
        key = st.text_input('Groq API key', type='password')
        st.link_button('Get a free-plan key ↗', 'https://console.groq.com/keys')
    speech_model = st.selectbox('Local speech model', ['base', 'small', 'medium', 'tiny'], disabled=transcription != 'Local')
    st.caption('Base is faster. Small/medium improve multilingual accuracy but need more time and memory. The first run downloads model weights.')
    ai_model = 'llama-3.3-70b-versatile'
    if writing == 'Groq':
        ai_model = st.text_input('Groq text model', value=ai_model)
    if writing == 'Ollama':
        ai_model = st.text_input('Installed Ollama model', value='qwen3:8b')
        st.caption('Start Ollama locally and pull the model first. No transcript is sent to a cloud provider in this mode.')
    st.divider()
    layout = st.selectbox('Vertical framing', ['Fit', 'Center crop'])
    st.caption('Fit keeps the full picture with black bars. Center crop fills the frame; review subjects near the edges.')
    burn = st.checkbox('Burn subtitles into the video', value=True)
    st.caption('Subtitle timing within speech segments is approximate. Review names and multilingual text before publishing.')
    st.divider()
    st.caption('Files stay in the outputs folder. No automatic uploads. Only process videos you have permission to reuse.')

st.markdown('<div class="eyebrow">FROM LONG FORM TO YOUR NEXT SHORT</div>', unsafe_allow_html=True)
st.title('Find the moment. Make it short.')
st.markdown('<p class="sub">One YouTube link. Standalone moments, vertical video, captions and a publishing kit — ready for your final edit.</p>', unsafe_allow_html=True)
st.write('')
with st.container(border=True):
    url = st.text_input('YouTube video link', placeholder='https://www.youtube.com/watch?v=…')
    a, b, c = st.columns(3)
    count = a.slider('Number of Shorts', 1, 8, 3)
    low = b.slider('Minimum duration (seconds)', 10, 60, 20, 5)
    high = c.slider('Maximum duration (seconds)', 15, 90, 60, 5)
    generate = st.button('✦ Find my Shorts', type='primary', use_container_width=True)
st.caption('The potential score is an editorial rubric, not a prediction of views. Analysis uses spoken content; silent, music-only, or visually driven videos need manual editing.')

if generate:
    try:
        normalized = engine.youtube_url(url)
        if low > high:
            raise ValueError('Minimum duration must be less than or equal to the maximum.')
        if (transcription == 'Groq' or writing == 'Groq') and not key:
            raise ValueError('Enter your Groq key in the sidebar, or select local processing.')
        folder = engine.OUTPUTS / uuid.uuid4().hex[:12]
        folder.mkdir(parents=True)
        with st.status('Preparing your source…', expanded=True) as status:
            def progress(message):
                status.update(label=message)
            source, info = engine.download(normalized, folder, progress)
            segments = engine.transcribe(source, folder, transcription, key, speech_model, progress)
            progress('Ranking standalone spoken moments…')
            clips = engine.select_clips(segments, info['title'], count, low, high)
            for i, clip in enumerate(clips):
                if writing != 'Local draft':
                    progress(f'Writing publishing metadata for Short {i+1}…')
                    try:
                        clip['metadata'] = engine.improve_metadata(clip, info['title'], writing, key, ai_model)
                    except Exception as exc:
                        st.warning(f'Short {i+1}: AI writing unavailable; using the local draft. {exc}')
                clip['score'] = engine.score(clip['text'], clip['metadata'], clip['end']-clip['start'])
            job = {'folder': str(folder), 'source': str(source), 'info': info, 'segments': segments, 'clips': clips}
            (folder / 'project.json').write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding='utf-8')
            st.session_state.job = job
            status.update(label=f'{len(clips)} moments ready for review', state='complete', expanded=False)
    except Exception as exc:
        st.error(str(exc))

# Projects survive app restarts and never include API keys.
with st.expander('Open a saved project'):
    projects = sorted(engine.OUTPUTS.glob('*/project.json'), key=lambda p:p.stat().st_mtime, reverse=True) if engine.OUTPUTS.exists() else []
    selected = st.selectbox('Saved projects', projects, format_func=lambda p:p.parent.name, index=0 if projects else None)
    if st.button('Open project', disabled=not projects):
        try:
            st.session_state.job = json.loads(selected.read_text(encoding='utf-8'))
            st.rerun()
        except (OSError, ValueError) as exc:
            st.error(f'Cannot open project: {exc}')

if 'job' in st.session_state:
    job = st.session_state.job
    st.divider()
    st.subheader(job['info']['title'])
    st.caption(f"{len(job['clips'])} selected moments · {job['info'].get('channel', '')} · {Path(job['folder']).name}")
    for i, clip in enumerate(job['clips']):
        ident = f"{Path(job['folder']).name}_{i}"
        clip_dir = Path(job['folder']) / f'short-{i+1}'
        with st.container(border=True):
            left, right = st.columns([1, 2])
            with left:
                st.markdown(f'#### {i+1:02} / Selected moment')
                st.write(f"{clip['start']:.1f}s → {clip['end']:.1f}s · {clip['end']-clip['start']:.1f} seconds")
                if (clip_dir / 'short.mp4').exists():
                    st.video(str(clip_dir / 'short.mp4'))
                else:
                    st.info('Review the transcript and metadata, then render your vertical video.')
                if st.button('Render / update video', key='render_'+ident, type='primary'):
                    try:
                        with st.spinner('Rendering 1080 × 1920 video. This may take a few minutes…'):
                            engine.render(Path(job['source']), clip_dir, clip, job['segments'], layout, burn)
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
            with right:
                meta = clip['metadata']
                # A form makes edits atomic and score/package updates explicit.
                with st.form('edit_'+ident):
                    title = st.text_input('Title', meta['title'], max_chars=100)
                    caption = st.text_area('Social caption', meta['caption'], height=80)
                    description = st.text_area('Description', meta['description'], height=140)
                    tags = st.text_input('Tags (comma separated)', ', '.join(meta['tags']))
                    hashtags = st.text_input('Hashtags (space separated)', ' '.join(meta['hashtags']))
                    if st.form_submit_button('Save edits & recalculate score'):
                        clip['metadata'] = {**meta, 'title': title, 'caption': caption, 'description': description,
                                            'tags': [t.strip() for t in tags.split(',') if t.strip()],
                                            'hashtags': hashtags.split()}
                        clip['score'] = engine.score(clip['text'], clip['metadata'], clip['end']-clip['start'])
                        (Path(job['folder']) / 'project.json').write_text(json.dumps(job, ensure_ascii=False, indent=2), encoding='utf-8')
                        st.rerun()
                st.caption(clip['metadata']['metadata_method'])
                st.metric('Virality potential · editorial estimate', f"{clip['score']['total']} / 100")
                with st.expander('Why this score?'):
                    st.json(clip['score']['factors'])
                    st.caption(clip['score']['basis'])
                    st.write(f"Estimated speech pace: {clip['score']['words_per_minute']} words/minute")
                    for tip in clip['score']['tips']:
                        st.write('• ' + tip)
                with st.expander('Clip transcript'):
                    st.write(clip['text'])
            engine.write_subtitles(clip_dir, job['segments'], clip['start'], clip['end']) if clip_dir.exists() else None
            if (clip_dir / 'short.mp4').exists():
                archive = engine.save_package(clip_dir, clip, job['info'])
                d1, d2, d3 = st.columns(3)
                d1.download_button('↓ Download MP4', (clip_dir / 'short.mp4').read_bytes(), f'short-{i+1}.mp4', 'video/mp4', key='mp4_'+ident)
                d2.download_button('↓ Subtitles (SRT)', (clip_dir / 'captions.srt').read_bytes(), f'short-{i+1}.srt', key='srt_'+ident)
                d3.download_button('↓ Full publishing kit', archive.read_bytes(), f'short-{i+1}-kit.zip', 'application/zip', key='zip_'+ident)
