# Sample Outputs

All images in this folder were generated with [`duckai_image.py`](../duckai_image.py) using the `gpt-6-luna` model. Generation is non-deterministic, so running the same prompt again will produce a different result.

The files here are resized to a maximum of 1024 px and re-encoded to keep the repository lightweight. The script itself saves the original image returned by duck.ai.

## 1. Default prompt — fox under a glowing mushroom

```bash
python duckai_image.py --prompt "create any image"
```

![Fox sitting under a glowing mushroom in an enchanted forest](sample-01.jpg)

## 2. Cozy reading nook

```bash
python duckai_image.py --prompt "a cozy reading nook with warm morning light, rain on the window, lush plants, storybook illustration"
```

![Cozy reading nook with a sleeping cat, plants, and rain outside the window](sample-02.jpg)

## 3. Neon city in the rain

```bash
python duckai_image.py --prompt "a neon-lit city street in the rain at night, cinematic cyberpunk atmosphere, reflections on wet pavement"
```

![Neon-lit city street at night with reflections on wet pavement](sample-03.jpg)
