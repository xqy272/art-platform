// Adapted from shadcn/ui Radix Rhea Button. Copyright (c) 2023 shadcn.
// See LICENSE.shadcn-ui.md beside the frontend package manifest.
import { Slot } from '@radix-ui/react-slot';
import { cva, type VariantProps } from 'class-variance-authority';
import type { ComponentProps } from 'react';

const buttonVariants = cva('button transition-colors select-none', {
  variants: {
    variant: { default: 'primary', outline: 'secondary', ghost: 'subtle' },
    size: { default: '', icon: 'icon' },
  },
  defaultVariants: { variant: 'default', size: 'default' },
});

export function WorkbenchButton({ className, variant = 'default', size = 'default', asChild = false,
  ...props }: ComponentProps<'button'> & VariantProps<typeof buttonVariants> & { asChild?: boolean }) {
  const Comp = asChild ? Slot : 'button';
  return <Comp data-slot="button" data-variant={variant} data-size={size}
    className={buttonVariants({ variant, size, className })} {...props} />;
}
