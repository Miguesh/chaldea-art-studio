# Third-party notices

Art Studio is authored by Miguesh. The [MIT project license](LICENSE) applies to Art Studio's original code and documentation. Third-party files, dependencies, services, model weights and user-supplied material keep their respective terms.

## Notices shipped with the frontend

| Component | Terms | Notice included in the frontend |
| --- | --- | --- |
| React, React DOM and Scheduler | MIT, Meta Platforms, Inc. and affiliates | [Exact package notice](frontend/public/licenses/react.txt) |
| Lucide React | ISC, Lucide contributors | [Exact package notice](frontend/public/licenses/lucide-and-feather.txt) |
| Icons derived from Feather | MIT, Cole Bemis | [Feather notice in the Lucide package](frontend/public/licenses/lucide-and-feather.txt) |

The license texts come from the installed versions in `frontend/package-lock.json`. Vite copies them into `dist/licenses/`. A running Studio serves these files at `/licenses/react.txt` and `/licenses/lucide-and-feather.txt`.

## Dependencies resolved at build time

`uv.lock` and `frontend/package-lock.json` record the dependency versions. Python packages retain their own license files, including Apache-2.0 for the AWS SDK packages, MPL-2.0 for Certifi and MIT-CMU for Pillow. Vite and other development tools are installed when building or testing. For a distributed image, wheel with dependencies or offline bundle, inventory the files actually shipped, preserve applicable license and source notices and review the licenses inherited from the base image. [Boto3](https://github.com/boto/boto3/blob/develop/LICENSE) · [Certifi](https://github.com/certifi/python-certifi) · [Pillow](https://github.com/python-pillow/Pillow/blob/main/LICENSE).

## Optional external services and models

| Component | Upstream reference |
| --- | --- |
| ComfyUI server | [ComfyUI GPL-3.0](https://github.com/Comfy-Org/ComfyUI/blob/master/LICENSE) |
| ComfyUI IPAdapter Plus node | [IPAdapter Plus GPL-3.0](https://github.com/cubiq/ComfyUI_IPAdapter_plus/blob/main/LICENSE) |
| IP-Adapter weights | [h94 distribution, Apache-2.0](https://huggingface.co/h94/IP-Adapter) |
| Illustrious XL checkpoints | [v1.1 model card](https://huggingface.co/OnomaAIResearch/Illustrious-XL-v1.1) and [v2.0 model card](https://huggingface.co/OnomaAIResearch/Illustrious-XL-v2.0) |
| Ollama runtime and Qwen model | [Ollama MIT](https://github.com/ollama/ollama/blob/main/LICENSE) and [Qwen3-VL-8B-Instruct Apache-2.0](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct) |

Art Studio connects to separately installed services over HTTP. The workflow JSON files describe how to call the installed nodes. The release contains workflow definitions and references, with external packages, checkpoints and the vision encoder installed separately. Check provenance and terms for the exact files and models used.

## User-supplied material and catalog references

Users control the rights to assets they import and any references they supply. An editorial approval allows the private assignment described by the consumer contract. Distribution requires rights recorded separately. The optional CHALDE.AI integration references the Fate/Grand Order catalog. Game names and materials remain with their respective rights holders. This is an independent project. [Art Studio rights and provenance](docs/artistic/licensing.md) · [Fate/Grand Order fan-work guidelines](https://www.fate-go.jp/guidelines/).
