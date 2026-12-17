/**
 * Thin overlay scrollbar wrapper for native `<textarea>` elements (Section 11 / A11).
 *
 * Keeps the `<textarea>` element's native focus, IME, selection, and keyboard
 * behavior untouched while hiding its native bar and rendering the shared
 * overlay thumb over its right edge via `useExternalOverlayScrollbar`.
 */
import {
  forwardRef,
  useCallback,
  useImperativeHandle,
  useRef,
  type TextareaHTMLAttributes,
} from 'react';
import { cx } from '../primitives';
import { useExternalOverlayScrollbar } from './VerticalScrollbarOverlay';

export interface ScrollableTextareaProps extends TextareaHTMLAttributes<HTMLTextAreaElement> {
  wrapperClassName?: string;
}

export const ScrollableTextarea = forwardRef<HTMLTextAreaElement, ScrollableTextareaProps>(
  function ScrollableTextarea({ className, wrapperClassName, onScroll, ...rest }, forwardedRef) {
    const textareaRef = useRef<HTMLTextAreaElement>(null);
    const { wake, layerNode } = useExternalOverlayScrollbar(textareaRef, 'compact');

    useImperativeHandle(forwardedRef, () => textareaRef.current as HTMLTextAreaElement, []);

    const handleScroll = useCallback(
      (e: React.UIEvent<HTMLTextAreaElement>) => {
        wake();
        onScroll?.(e);
      },
      [wake, onScroll],
    );

    return (
      <div className={cx('tobi-scroll-area', wrapperClassName)}>
        <textarea
          ref={textareaRef}
          onScroll={handleScroll}
          className={cx('tobi-scroll-viewport pr-inset-md', className)}
          {...rest}
        />
        {layerNode}
      </div>
    );
  },
);
