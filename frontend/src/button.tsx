import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";

const variants = cva(
  "focus-visible:outline-2 focus-visible:outline-offset-2 disabled:pointer-events-none",
  {
    variants: { variant: { default: "primary", ghost: "", outline: "border" } },
    defaultVariants: { variant: "ghost" },
  },
);
type Props = React.ComponentProps<"button"> &
  VariantProps<typeof variants> & { asChild?: boolean };
export function Button({
  asChild = false,
  className,
  variant,
  ...props
}: Props) {
  const Comp = asChild ? Slot : "button";
  return (
    <Comp
      data-slot="button"
      className={variants({ variant, className })}
      {...props}
    />
  );
}
