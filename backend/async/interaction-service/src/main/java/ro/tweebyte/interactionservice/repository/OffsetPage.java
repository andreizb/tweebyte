/*
 * Copyright 2026 Tweebyte contributors
 * SPDX-License-Identifier: MIT
 */

package ro.tweebyte.interactionservice.repository;

import org.springframework.data.domain.Pageable;
import org.springframework.data.domain.Sort;

/** Preserves the requested row offset, including offsets between page boundaries. */
record OffsetPage(long offset, int size) implements Pageable {
	OffsetPage {
		if (offset < 0 || size < 1) {
			throw new IllegalArgumentException("Invalid offset or page size");
		}
	}

	@Override
	public int getPageNumber() {
		return Math.toIntExact(offset / size);
	}

	@Override
	public int getPageSize() {
		return size;
	}

	@Override
	public long getOffset() {
		return offset;
	}

	@Override
	public Sort getSort() {
		return Sort.unsorted();
	}

	@Override
	public Pageable next() {
		return new OffsetPage(Math.addExact(offset, size), size);
	}

	@Override
	public Pageable previousOrFirst() {
		return new OffsetPage(Math.max(0, offset - size), size);
	}

	@Override
	public Pageable first() {
		return new OffsetPage(0, size);
	}

	@Override
	public Pageable withPage(int page) {
		return new OffsetPage(Math.multiplyExact((long) page, size), size);
	}

	@Override
	public boolean hasPrevious() {
		return offset > 0;
	}
}
