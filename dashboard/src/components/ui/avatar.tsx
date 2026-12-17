import type { HTMLAttributes, ImgHTMLAttributes } from 'react';
export const Avatar = (props: HTMLAttributes<HTMLSpanElement>) => <span {...props}/>;
export const AvatarFallback = (props: HTMLAttributes<HTMLSpanElement>) => <span {...props}/>;
export const AvatarImage = (props: ImgHTMLAttributes<HTMLImageElement>) => <img {...props}/>;
