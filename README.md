# RAPTOR Studio

A reliability block diagram (RBD) simulator for Windows, macOS and Linux. Draw a system of parts that fail and are
repaired, simulate it thousands of times, and see its availability, reliability, maintenance, spares and cost. Then
find out **what drives the downtime, and which fix is worth making**.

![RAPTOR Studio: draw a system, simulate it, see what drives the downtime, test a fix (animated tour of the application)](https://raw.githubusercontent.com/openpowershift/RaptorStudio/main/docs/readme/app-tour.gif)

**[Download](https://github.com/openpowershift/RaptorStudio/releases)** ·
**[Documentation](https://openpowershift.github.io/RaptorStudio/)** ·
**[First model in 20 minutes](https://openpowershift.github.io/RaptorStudio/raptor-studio/user-guide-start/ch01-first-model.html)** ·
**[What is new since Raptor 7](https://github.com/openpowershift/RaptorStudio/blob/main/docs/SINCE_RAPTOR7.md)**

## Why use it

- **Results you can trust.** The simulation engine is a port of Raptor 7, checked event by event against Raptor 7's
  own output for over 240 models. Raptor 7 models (`.rbd`) open and save here.
- **It says why.** After a run, the **Story** explains in words what took the system down, and **Drivers** ranks
  every part by its share of the downtime, by cause.
- **It tests the fix.** **Recommend** tries a change for each top driver and **What If** compares your own, on the
  same random futures as the base model. Both say when a gain is only noise.
- **It catches mistakes.** The **Advisor** checks the model as a reviewer would, and many findings come with a
  one-step fix.
- **It sizes the support.** Optimisers search for the least spare stock, the best maintenance interval and the
  smallest crew that meet a target.
- **It fits your tools.** The command line gives machine-readable results, `.rbds` model files are JSON that you can
  compare, and models convert to and from Isograph Availability Workbench 5.0, with a report of what does not carry over.

## Install

**Application.** Download the installer for your platform from the
[Releases page](https://github.com/openpowershift/RaptorStudio/releases). The builds are not signed, so Windows and
macOS ask you to confirm the first launch.

**Command line and AI-assistant server.** These need Python 3.12 or newer:

```bash
pip install raptor-studio              # the application and the command line
pip install "raptor-studio[mcp]"       # plus the MCP server for AI assistants
```

The [install guide](https://openpowershift.github.io/RaptorStudio/raptor-studio/install.html) covers each platform,
file types, the first-launch warnings and common problems.

## From the command line

```bash
raptor advise model.rbds             # what looks wrong or unwise, with fixes
raptor run model.rbds -n 200 -j 4    # 200 runs on 4 processes
raptor explain model.rbds --story    # what drives the downtime, in words
raptor recommend model.rbds -n 200   # a tested change for each top driver
```

`raptor help` lists every command. The
[command-line chapter](https://openpowershift.github.io/RaptorStudio/raptor-studio/user-guide-analysis/ch-cli.html)
automates a whole study.

## From an AI assistant

The MCP server has 111 tools (110 with `--no-render`) that let an assistant build, check, run, explain and improve a
model. This recording shows real tool calls and results; the assistant's narration is scripted.

![An assistant builds a cooling-loop model, simulates it, finds what drives its downtime and recommends a tested fix through the MCP server](https://raw.githubusercontent.com/openpowershift/RaptorStudio/main/docs/readme/mcp-demo.gif)

The [MCP guide](https://github.com/openpowershift/RaptorStudio/blob/main/docs/MCP.md) covers setup.

## Learn more

The documentation is [online](https://openpowershift.github.io/RaptorStudio/), in the application (**F1**), and in
the PDF manual that comes with every release.

- **User Guide:** _Break It Before It Breaks_, 32 chapters from a river gauge to a solar plant, with a model for each.
- **Reference Manual:** every window, field and command.
- **Methods:** the [standards and fidelity page](https://openpowershift.github.io/RaptorStudio/raptor-studio/reference-topics/standards-and-fidelity.html)
  says how the engine is checked and what it covers of
  [IEC 61078](https://github.com/openpowershift/RaptorStudio/blob/main/docs/IEC61078.md). It is not a certified
  implementation of the standard.

To help, start with [CONTRIBUTING.md](https://github.com/openpowershift/RaptorStudio/blob/main/CONTRIBUTING.md).
The [roadmap](https://github.com/openpowershift/RaptorStudio/blob/main/docs/ROADMAP.md) lists ideas for later.

## Licence & credits

RAPTOR was created at ARINC (Chuck Carter, Steve Brown, Tony Malerich, Elizabeth Grimes) and released publicly by
**Booz Allen Hamilton** — many thanks to them. Material derived from it is under the
[Booz Allen Public License v1.0](https://github.com/openpowershift/RaptorStudio/blob/main/LICENSE). Anyone may use,
modify and share it, but a commercial entity may use it only for its internal business and for services to government
and non-profit organisations, and nobody may charge a fee for it without Booz Allen Hamilton's permission.

New code in this port is under the
[Apache License 2.0](https://github.com/openpowershift/RaptorStudio/blob/main/LICENSES/Apache-2.0.txt). See
[NOTICE.md](https://github.com/openpowershift/RaptorStudio/blob/main/NOTICE.md) for the details.

<!-- mcp-name: io.github.OpenPowerShift/raptor-studio -->
