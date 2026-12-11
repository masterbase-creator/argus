# Argus code sandbox. Runs with --network none, read-only root, no capabilities, as nobody.
# Libraries are baked in because the container can never reach the network at runtime.
FROM python:3.12-slim
# pytest/ruff/mypy let the Software Engineer agent run a repo's tests and linters offline (repo_run).
# imageio/reportlab/python-docx/openpyxl/python-pptx/pypdf: so agent skills' scripts (GIFs, posters, documents) run offline.
RUN pip install --no-cache-dir numpy pandas matplotlib scipy sympy pillow pytest ruff mypy \
    imageio reportlab python-docx openpyxl python-pptx pypdf \
 && useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin sandbox
USER 10001
WORKDIR /work
ENV MPLBACKEND=Agg MPLCONFIGDIR=/tmp PYTHONDONTWRITEBYTECODE=1
