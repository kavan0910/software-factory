import React from "react";
import { Composition } from "remotion";
import { Treatment, Props } from "./Treatment";
import { TOTAL, FPS } from "./timeline";

export const Root: React.FC = () => (
  <Composition id="Treatment" component={Treatment as React.FC<Props>} durationInFrames={TOTAL} fps={FPS} width={1920} height={1080} defaultProps={{ music: true } as Props} />
);
