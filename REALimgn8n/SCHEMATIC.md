# IMGN8N schematic

Update this diagram whenever the design changes. Dashed lines mean not decided
or not connected. "Running" means it has answered on the device.

```mermaid
flowchart TB
  subgraph design["Design flow"]
    direction LR
    P["Design program on Linux Mint<br/>(name to confirm)"]:::open --> K["Krita<br/>finalizes designs"] --> F["Finished product"]
  end
  subgraph moto["Moto"]
    S["IMGN8N service and supervisor<br/>(running on the Moto)"]:::built
    L["Android launcher<br/>(newest source not built on the phone)"]
  end
  R["REVVL<br/>Claude app, controller via Termux"]
  R -. "Wi-Fi debugging: pairing fails" .-> S
  P -. "file transfer (planned)" .-> S
  classDef built stroke:#2e7d32,stroke-width:2px
  classDef open stroke-dasharray:5 4
```
