# Installation

Use Python 3.10+ and Git.

```bash
pip install codegraphx
```

For development, clone the source and install the test dependencies.

```bash
git clone https://github.com/fourwich/codegraph
cd codegraph
python -m venv .venv
source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -e ".[dev,serve,llm,mcp]"
pytest -q
```

## Run the Docker visualizer

Build the image from a current CodeGraph checkout. Run the graph viewer against
an indexed workspace and bind the published port to loopback.

```bash
docker build -t codegraph-local .
docker run --rm -p 127.0.0.1:8080:8080 -v "/path/to/repo:/workspace" codegraph-local
```
