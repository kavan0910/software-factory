import React from "react";
import { Composition } from "remotion";
import { Keynote, KeynoteProps } from "./Keynote";
import { TOTAL, FPS } from "./timeline";

export const Root: React.FC = () => (
  <Composition id="Keynote" component={Keynote as React.FC<KeynoteProps>} durationInFrames={TOTAL} fps={FPS} width={1920} height={1080} defaultProps={{ music: true } as KeynoteProps} />
);
