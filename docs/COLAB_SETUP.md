# Free Remote GPU Setup (Google Colab / Kaggle)

You can run real AI video generation for free using Google Colab's free T4 GPU or Kaggle's free GPU (30 hours/week).

---

## 🚀 Quickest Way: Google Colab (Free T4 GPU)

1. Open **[Google Colab](https://colab.research.google.com/)** in your browser.
2. Click **New Notebook**.
3. In the menu, go to **Runtime → Change runtime type** and select **T4 GPU** (Hardware accelerator).
4. Paste this code into the code cell and click **Play (Run cell)**:

```python
# 1. Clone ComfyUI and install dependencies
!git clone https://github.com/comfyanonymous/ComfyUI.git
%cd ComfyUI
!pip install -q -r requirements.txt

# 2. Download LTX-Video 2B model + Text encoder
!mkdir -p models/checkpoints models/clip
!aria2c -x 16 -s 16 -o ltx-video-2b-v0.9.5.safetensors "https://huggingface.co/Lightricks/LTX-Video/resolve/main/ltx-video-2b-v0.9.5.safetensors" --dir=models/checkpoints || \
 wget -O models/checkpoints/ltx-video-2b-v0.9.5.safetensors "https://huggingface.co/Lightricks/LTX-Video/resolve/main/ltx-video-2b-v0.9.5.safetensors"

!aria2c -x 16 -s 16 -o t5xxl_fp16.safetensors "https://huggingface.co/comfyanonymous/draw-things-models/resolve/main/t5xxl_fp16.safetensors" --dir=models/clip || \
 wget -O models/clip/t5xxl_fp16.safetensors "https://huggingface.co/comfyanonymous/draw-things-models/resolve/main/t5xxl_fp16.safetensors"

# 3. Download Cloudflared for free URL tunnel
!wget -q https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64 -O /tmp/cloudflared
!chmod +x /tmp/cloudflared

# 4. Start ComfyUI & Tunnel
import subprocess, time, re
print("Starting ComfyUI server...")
subprocess.Popen(["python", "main.py", "--dont-print-server", "--lowvram"])
time.sleep(8)

print("Opening Cloudflare tunnel...")
proc = subprocess.Popen(["/tmp/cloudflared", "tunnel", "--url", "http://127.0.0.1:8188"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
for line in proc.stdout:
    if "trycloudflare.com" in line:
        match = re.search(r'https://[a-zA-Z0-9-]+\.trycloudflare\.com', line)
        if match:
            print("\n" + "="*60)
            print("  YOUR TUNNEL URL:")
            print(f"  {match.group(0)}")
            print("="*60 + "\n")
            print("Copy the URL above, open LowPoly Continuum -> ⚙ Settings -> Remote GPUs, and paste it!")
            break
```

5. After ~1–2 minutes, it will print a link that looks like:
   `https://random-words.trycloudflare.com`
6. Copy that URL!
7. Back in LowPoly Continuum:
   - Click **⚙ Settings** (or **AI Console → Models**).
   - In **Remote GPUs**, paste the URL into the **URL** box.
   - Click **Add GPU**.
8. Now when you run a scene, pick **ComfyUI** (or leave it on Auto).

---

## ⚡ Don't want to set up Colab right now?

You don't need Colab to use the app right now! 

- Leave the video model set to **`Procedural demo (placeholder)`** or **`Auto`**.
- The app will render complete scenes with character dialogue, lip-sync, and camera movement locally on your laptop in seconds, completely free.
