# Custombuild

Custombuild turns a parametric furniture design into a revision that a workshop can quote and prepare in its own CAM system. The customer edits a 3D model and downloads part drawings, a cut list, hardware and assembly instructions. Each product profile defines its supported geometry and production checks.

## Start locally

Use Docker with Compose v2. Create the development environment file the first time you start the project. Preserve any existing `.env`.

```bash
cp -n .env.example .env
docker compose up --build
```

Open the workbench at [localhost:3000](http://localhost:3000). The API documentation is at [localhost:8000/docs](http://localhost:8000/docs). The local stack seeds two separate demo organisations. Production deployments use OIDC and separate credentials. [Environment setup](docs/ENVIRONMENTS.md) · [Operations](docs/OPERATIONS.md)

## Choose a workspace

| Workspace | Starting point | Output |
| --- | --- | --- |
| [Bookcase studio](http://localhost:3000/) | Edit a shelving design or start from a visual template. | Supported bookcases can enter design review. Concept templates can be saved and reopened. |
| [Furniture designer](http://localhost:3000/furniture) | Configure shelves, tables, chairs and chests of drawers. | Revision-bound geometry, drawings and assembly data for the selected furniture profile. |
| [Measured assembly](http://localhost:3000/assembly) | Work with measured parts or a constructed profile such as the S1 sideboard or B1 trestle. | Assembly and machining information according to the profile. |

For the walnut bookcase with six hinged doors, open the shelving designer and choose **Öppna valnötsbokhylla med sex gångjärnsluckor**. Save the revision and choose **Skapa granskningspaket** to download the package. [Open shelving designer](http://localhost:3000/furniture?family=shelving) · [Reference dimensions and workshop package](docs/BOOKCASE_DELIVERY.md)

## Verify changes

| Command | What it checks |
| --- | --- |
| `make install` | Installs the pinned Python, CAD and web dependencies. |
| `make product-acceptance` | Runs five work orders per product profile and writes the results to `test-results/product-acceptance.md`. |
| `make check` | Runs the local code, test, coverage, contract, build and environment checks. Docker and Compose are needed for the environment check. |
| `python3 scripts/live_acceptance.py --base-url http://127.0.0.1:8000` | Exercises the running Compose stack over HTTP. |

## Find the technical detail

- [Documentation index](docs/README.md) lists current product, engineering and operations guides, with dated evidence in the archive.
- [Workbench and workshop handoff](docs/WORKBENCH.md) describes the design flow and generated files. For an executable CAM candidate the workshop supplies the machine profile and accepts the setup. [CAM handoff](docs/CAM_CANDIDATE_WORKSHOP_HANDOFF.md)
- [Architecture](docs/ARCHITECTURE.md) covers the web app, API, worker, domain rules, CAD and manufacturing packages. [Repository working agreement](AGENTS.md)

The repository is covered by its proprietary [licence](LICENSE).
