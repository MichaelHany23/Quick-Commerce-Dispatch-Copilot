/**
 * Prototype-compatible map entry point.
 *
 * The thin-slice map is rendered by a single data-driven canvas (see
 * MapCanvas.tsx) rather than one SVG DOM node per order or rider.
 */
export { MapCanvas as CairoMap } from "./MapCanvas";
export type { MapCanvasProps } from "./MapCanvas";
export {
  buildMapGeometry,
  hitTestMapGeometry,
  parseCoordinate,
  pointCoordinate,
} from "./mapGeometry";
export type { MapGeometry, MapSelection, MapStoreInput } from "./mapGeometry";
