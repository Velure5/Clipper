import os
import json
import tempfile
import shutil
from datetime import datetime
from flask import Flask, request, jsonify, send_file
from flask_cors import CORS
import yt_dlp
import subprocess
import uuid
import re

app = Flask(__name__)
CORS(app)

# Create downloads directory if it doesn't exist
DOWNLOADS_DIR = "downloads"
if not os.path.exists(DOWNLOADS_DIR):
    os.makedirs(DOWNLOADS_DIR)

def clean_downloads_folder():
    """Clean out the downloads folder to prevent accumulation of old files"""
    try:
        if os.path.exists(DOWNLOADS_DIR):
            for item in os.listdir(DOWNLOADS_DIR):
                item_path = os.path.join(DOWNLOADS_DIR, item)
                if os.path.isdir(item_path):
                    shutil.rmtree(item_path)
                elif os.path.isfile(item_path):
                    os.remove(item_path)
            print(f"✓ Cleaned downloads folder")
    except Exception as e:
        print(f"⚠ Warning: Could not clean downloads folder: {str(e)}")

def check_ffmpeg():
    """Check if ffmpeg is available"""
    try:
        result = subprocess.run(['ffmpeg', '-version'], capture_output=True, text=True)
        return result.returncode == 0
    except FileNotFoundError:
        return False

def get_video_info(url):
    """Get video information using yt-dlp"""
    ydl_opts = {
        'quiet': True,
        'no_warnings': True,
        'extract_flat': True,
        'nocheckcertificate': True,
        'ignoreerrors': False,
        'logtostderr': False,
        'geo_bypass': True,
        'geo_bypass_country': 'US',
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-us,en;q=0.5',
            'Sec-Fetch-Mode': 'navigate',
        }
    }
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=False)
            return {
                'title': info.get('title', 'Unknown'),
                'duration': info.get('duration', 0),
                'uploader': info.get('uploader', 'Unknown'),
                'thumbnail': info.get('thumbnail', ''),
                'webpage_url': info.get('webpage_url', url)
            }
    except Exception as e:
        raise Exception(f"Failed to get video info: {str(e)}")

def download_video_with_subtitles(url, output_path, session_dir, include_subtitles=False):
    """Download video and subtitles using yt-dlp"""
    ydl_opts = {
        'format': 'best[ext=mp4]/best',
        'outtmpl': output_path,
        'quiet': True,
        'no_warnings': True,
        'nocheckcertificate': True,
        'ignoreerrors': False,
        'logtostderr': False,
        'geo_bypass': True,
        'geo_bypass_country': 'US',
        'http_headers': {
            'User-Agent': 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8',
            'Accept-Language': 'en-us,en;q=0.5',
            'Sec-Fetch-Mode': 'navigate',
        },
        'cookiefile': None,
        'cookiesfrombrowser': None,
        'extractor_retries': 3,
        'retries': 3,
        'fragment_retries': 3,
        'skip_unavailable_fragments': True,
        'keepvideo': False,
        'writesubtitles': include_subtitles,
        'writeautomaticsub': include_subtitles,
        'subtitleslangs': ['en', 'en-US', 'en-GB'] if include_subtitles else [],
        'writethumbnail': False,
        'writeinfojson': False,
        'writedescription': False,
        'writeannotations': False,
        'writecomments': False,
        'getcomments': False,
    }
    
    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            ydl.download([url])
        
        # Find subtitle files if they were downloaded
        subtitle_files = []
        if include_subtitles:
            for file in os.listdir(session_dir):
                if file.endswith('.vtt') or file.endswith('.srt'):
                    subtitle_files.append(os.path.join(session_dir, file))
        
        return subtitle_files
    except Exception as e:
        raise Exception(f"Failed to download video: {str(e)}")

def get_video_duration(video_path):
    """Get video duration using ffmpeg"""
    try:
        cmd = [
            'ffprobe', 
            '-v', 'quiet', 
            '-show_entries', 'format=duration', 
            '-of', 'csv=p=0', 
            video_path
        ]
        result = subprocess.run(cmd, capture_output=True, text=True)
        if result.returncode == 0:
            return float(result.stdout.strip())
        else:
            raise Exception(f"ffprobe failed: {result.stderr}")
    except Exception as e:
        raise Exception(f"Failed to get video duration: {str(e)}")

def create_subtitle_filter(subtitle_file, settings):
    """Create ffmpeg subtitle filter with custom settings"""
    # Convert hex colors to ffmpeg format
    font_color = settings.get('fontColor', '#ffffff').replace('#', '&H')
    outline_color = settings.get('outlineColor', '#000000').replace('#', '&H')
    
    # Build subtitle style
    style = f"FontSize={settings.get('fontSize', 24)},PrimaryColour={font_color},OutlineColour={outline_color},BorderStyle=3,Outline={settings.get('outlineWidth', 2)}"
    
    # Create subtitle filter
    subtitle_filter = f"subtitles={subtitle_file}:force_style='{style}'"
    
    return subtitle_filter

def split_video_with_subtitles(video_path, clip_length, session_id, subtitle_files=None, subtitle_settings=None):
    """Split video into clips using ffmpeg, optionally with subtitles"""
    clips = []
    clip_number = 1
    
    try:
        # Get video duration
        duration = get_video_duration(video_path)
        
        start_time = 0
        
        while start_time < duration:
            end_time = min(start_time + clip_length, duration)
            
            # Generate clip filename
            clip_filename = f"clip_{clip_number:03d}.mp4"
            clip_path = os.path.join(DOWNLOADS_DIR, session_id, clip_filename)
            
            # Build ffmpeg command
            cmd = [
                'ffmpeg',
                '-i', video_path,
                '-ss', str(start_time),
                '-t', str(end_time - start_time),
                '-avoid_negative_ts', 'make_zero',
                '-y',  # Overwrite output files
            ]
            
            # Add subtitle input if available
            if subtitle_files and len(subtitle_files) > 0 and subtitle_settings:
                # Use the first available subtitle file
                subtitle_file = subtitle_files[0]
                subtitle_filter = create_subtitle_filter(subtitle_file, subtitle_settings)
                cmd.extend(['-vf', subtitle_filter])
                cmd.extend(['-c:a', 'aac'])  # Re-encode audio when adding subtitles
            else:
                cmd.extend(['-c', 'copy'])  # Copy streams without re-encoding
            
            cmd.append(clip_path)
            
            result = subprocess.run(cmd, capture_output=True, text=True)
            
            if result.returncode != 0:
                raise Exception(f"ffmpeg failed for clip {clip_number}: {result.stderr}")
            
            # Verify clip was created
            if not os.path.exists(clip_path):
                raise Exception(f"Clip file was not created: {clip_filename}")
            
            # Add clip info
            clips.append({
                'id': clip_number,
                'name': f'Clip {clip_number} ({format_time(start_time)} - {format_time(end_time)})',
                'filename': clip_filename,
                'startTime': start_time,
                'endTime': end_time,
                'duration': end_time - start_time,
                'hasSubtitles': subtitle_files is not None and len(subtitle_files) > 0
            })
            
            start_time += clip_length
            clip_number += 1
                
        return clips, duration
        
    except Exception as e:
        raise Exception(f"Failed to split video: {str(e)}")

def format_time(seconds):
    """Format seconds to MM:SS"""
    mins = int(seconds // 60)
    secs = int(seconds % 60)
    return f"{mins}:{secs:02d}"

@app.route('/api/process-video', methods=['POST'])
def process_video():
    try:
        data = request.get_json()
        url = data.get('url')
        clip_length = data.get('clipLength', 30)
        include_subtitles = data.get('includeSubtitles', False)
        subtitle_settings = data.get('subtitleSettings', {})
        
        if not url:
            return jsonify({'error': 'URL is required'}), 400
        
        # Validate URL
        if 'youtube.com/watch' not in url and 'youtu.be/' not in url:
            return jsonify({'error': 'Please enter a valid YouTube URL'}), 400
        
        # Validate clip length
        if clip_length < 10 or clip_length > 120:
            return jsonify({'error': 'Clip length must be between 10 and 120 seconds'}), 400
        
        # Check ffmpeg availability
        if not check_ffmpeg():
            return jsonify({'error': 'ffmpeg is not installed. Please install ffmpeg to process videos.'}), 500
        
        # Clean downloads folder at the start of each new processing session
        clean_downloads_folder()
        
        # Generate session ID for this request
        session_id = str(uuid.uuid4())
        session_dir = os.path.join(DOWNLOADS_DIR, session_id)
        os.makedirs(session_dir, exist_ok=True)
        
        # Get video info
        video_info = get_video_info(url)
        
        # Download video and subtitles
        video_filename = f"video_{session_id}.mp4"
        video_path = os.path.join(session_dir, video_filename)
        
        subtitle_files = download_video_with_subtitles(url, video_path, session_dir, include_subtitles)
        
        # Verify video file exists
        if not os.path.exists(video_path):
            raise Exception("Downloaded video file not found")
        
        # Split video into clips with subtitles
        clips, total_duration = split_video_with_subtitles(
            video_path, 
            clip_length, 
            session_id, 
            subtitle_files if include_subtitles else None,
            subtitle_settings if include_subtitles else None
        )
        
        # Clean up original video file
        if os.path.exists(video_path):
            os.remove(video_path)
        
        # Clean up subtitle files
        for subtitle_file in subtitle_files:
            if os.path.exists(subtitle_file):
                os.remove(subtitle_file)
        
        return jsonify({
            'success': True,
            'clips': clips,
            'videoDuration': total_duration,
            'videoTitle': video_info['title'],
            'uploader': video_info['uploader'],
            'sessionId': session_id,
            'hasSubtitles': len(subtitle_files) > 0
        })
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/download/<session_id>/<filename>')
def download_clip(session_id, filename):
    """Download a specific clip"""
    try:
        file_path = os.path.join(DOWNLOADS_DIR, session_id, filename)
        
        if not os.path.exists(file_path):
            return jsonify({'error': 'File not found'}), 404
        
        return send_file(file_path, as_attachment=True, download_name=filename)
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/cleanup/<session_id>', methods=['DELETE'])
def cleanup_session(session_id):
    """Clean up session files"""
    try:
        session_dir = os.path.join(DOWNLOADS_DIR, session_id)
        
        if os.path.exists(session_dir):
            shutil.rmtree(session_dir)
        
        return jsonify({'success': True})
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/cleanup-all', methods=['DELETE'])
def cleanup_all():
    """Clean up all files in downloads folder"""
    try:
        clean_downloads_folder()
        return jsonify({'success': True, 'message': 'Downloads folder cleaned successfully'})
        
    except Exception as e:
        return jsonify({'error': str(e)}), 500

@app.route('/api/health')
def health_check():
    """Health check endpoint"""
    ffmpeg_available = check_ffmpeg()
    return jsonify({
        'status': 'healthy', 
        'timestamp': datetime.now().isoformat(),
        'ffmpeg_available': ffmpeg_available
    })

if __name__ == '__main__':
    print("Starting YouTube Video Clipper Backend...")
    print("Server will be available at: http://localhost:5001")
    print("API Endpoints:")
    print("  POST /api/process-video - Process YouTube video")
    print("  GET  /api/download/<session_id>/<filename> - Download clip")
    print("  DELETE /api/cleanup/<session_id> - Clean up session")
    print("  GET  /api/health - Health check")
    
    # Check ffmpeg availability
    if check_ffmpeg():
        print("✓ ffmpeg is available")
    else:
        print("⚠ ffmpeg is not available - video processing will fail")
        print("  Install ffmpeg: brew install ffmpeg")
    
    app.run(debug=True, host='0.0.0.0', port=5001) 